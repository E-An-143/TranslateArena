"""Parallel translations, independent retries and optional review."""
import asyncio
import logging
import time
from typing import Callable

from arena.agents.judge_agent import JudgeAgent
from arena.agents.systemone_judge_agent import SystemOneJudgeAgent
from arena.agents.translator_agent import TranslatorAgent
from arena.config import DEFAULT_MODEL
from arena.models import AGENT_IDS, ROLE_IDS, JudgePreferences, TranslationRecord
from arena.providers.base_provider import ProviderError


class TranslationOrchestrator:
    def __init__(self, providers, emit: Callable[[dict], None], *, models=None,
                 judge_config: JudgePreferences | None = None, systemone_provider=None):
        self.providers = providers if isinstance(providers, dict) else {role: providers for role in ROLE_IDS}
        self.models = models or {}
        self.judge_config = judge_config or JudgePreferences()
        self.systemone_provider = systemone_provider
        self.emit = emit
        self._started = 0.0
        self._previous_elapsed = 0.0
        self._tracking = {role for role, provider in self.providers.items() if hasattr(provider, "on_request")}
        self._track_systemone = systemone_provider is not None and hasattr(systemone_provider, "on_request")
        self._keys = {}
        self._retry_keys = {}
        self._accept_retries = True
        self._candidate_tasks = {}
        self._judge_task = None
        self._pending_retries = set()
        self._retry_event = asyncio.Event()

    def request_retry(self, agent_id, *, key=None):
        """Called on the network loop; a click replaces only this agent's task."""
        if not self._accept_retries or agent_id not in AGENT_IDS:
            return False
        if key is not None:
            self._retry_keys[agent_id] = key
        self._pending_retries.add(agent_id)
        self._retry_event.set()
        return True

    @staticmethod
    def _clear_judgement(record):
        record.error, record.judge = "", {}
        record.active_judges = []
        record.llm_judge_status, record.llm_judge_error = "", ""
        record.judge_reasoning, record.judge_preview, record.judge_attempt = "", "", 0
        record.judge_usage, record.judge_latency = {}, 0
        record.systemone_judges = {}

    async def _apply_retries(self, record):
        requested = self._pending_retries
        self._pending_retries = set()
        self._retry_event.clear()
        self._clear_judgement(record)
        record.stage = "translating"
        previous = [self._candidate_tasks.pop(agent_id) for agent_id in requested
                    if agent_id in self._candidate_tasks]
        for task in previous:
            task.cancel()
        if previous:
            # Close old streams before a replacement can publish into the same candidate.
            await asyncio.gather(*previous, return_exceptions=True)
        for config in record.agents:
            if config.id in requested:
                self._keys[config.id] = self._retry_keys.pop(config.id, self._keys.get(config.id, ""))
                self._candidate_tasks[config.id] = asyncio.create_task(
                    self._translate(record, config, self._keys.get(config.id, "")))
        self.publish(record)

    async def _wait_candidates(self, record):
        while True:
            if self._pending_retries:
                await self._apply_retries(record)
            completed = [agent_id for agent_id, task in self._candidate_tasks.items() if task.done()]
            if completed:
                await asyncio.gather(*(self._candidate_tasks.pop(agent_id) for agent_id in completed),
                                     return_exceptions=True)
            if not self._candidate_tasks:
                if self._pending_retries:
                    continue
                return
            wake = asyncio.create_task(self._retry_event.wait())
            try:
                await asyncio.wait([*self._candidate_tasks.values(), wake], return_when=asyncio.FIRST_COMPLETED)
            finally:
                wake.cancel()
                await asyncio.gather(wake, return_exceptions=True)

    async def _judge_current_candidates(self, record, judge_key, systemone_key=""):
        while True:
            if self._pending_retries:
                await self._wait_candidates(record)
            self._judge_task = asyncio.create_task(self._judge(record, judge_key, systemone_key))
            wake = asyncio.create_task(self._retry_event.wait())
            try:
                await asyncio.wait([self._judge_task, wake], return_when=asyncio.FIRST_COMPLETED)
            finally:
                wake.cancel()
                await asyncio.gather(wake, return_exceptions=True)
            if self._pending_retries:
                self._judge_task.cancel()
                await asyncio.gather(self._judge_task, return_exceptions=True)
                self._judge_task = None
                self._clear_judgement(record)
                continue
            await self._judge_task
            self._judge_task = None
            return

    async def _cancel_tasks(self):
        tasks = [*self._candidate_tasks.values()]
        if self._judge_task is not None:
            tasks.append(self._judge_task)
        for task in tasks:
            task.cancel()
        if tasks:
            cleanup = asyncio.gather(*tasks, return_exceptions=True)
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    pass  # Repeated Cancel clicks must not interrupt stream cleanup.
        self._candidate_tasks.clear()
        self._judge_task = None

    def publish(self, record):
        record.elapsed = self._previous_elapsed + time.monotonic() - self._started
        self.emit(record.to_dict())

    def count_request(self, record):
        record.call_count += 1
        self.publish(record)

    def _stream_updates(self, record, candidate):
        last_publish = 0.0

        def update(delta):
            nonlocal last_publish
            candidate.reasoning += delta.reasoning
            candidate.preview += delta.text
            now = time.monotonic()
            if now - last_publish >= 0.08:
                self.publish(record)
                last_publish = now
        return update

    async def _translate(self, record, config, key):
        candidate = record.candidates[config.id]
        candidate.status, candidate.error = "running", ""
        candidate.text, candidate.reasoning, candidate.preview = "", "", ""
        candidate.usage = {}
        self.publish(record)
        try:
            agent = TranslatorAgent(self.providers[config.id], config, key, self.models.get(config.id, DEFAULT_MODEL))
            response = await agent.translate(record, self._stream_updates(record, candidate))
            candidate.text, candidate.usage = response.text, response.usage
            candidate.preview, candidate.reasoning = response.text, response.reasoning
            candidate.status = "success"
            if config.id not in self._tracking:
                record.call_count += response.requests
        except asyncio.CancelledError:
            candidate.status = "cancelled"
            raise
        except ProviderError as exc:
            candidate.status, candidate.error = "error", str(exc)
            if config.id not in self._tracking:
                record.call_count += exc.requests
        except Exception:
            candidate.status, candidate.error = "error", "此路翻译遇到问题，可单独重试。"
            if config.id not in self._tracking:
                record.call_count += 1
        finally:
            self.publish(record)

    async def _run_llm_judge(self, record, candidates, judge_key):
        last_publish = 0.0

        def start_attempt(attempt):
            nonlocal last_publish
            record.judge_attempt = attempt
            record.judge_reasoning, record.judge_preview = "", ""
            last_publish = 0.0
            self.publish(record)

        def update(delta):
            nonlocal last_publish
            record.judge_reasoning += delta.reasoning
            record.judge_preview += delta.text
            now = time.monotonic()
            if now - last_publish >= 0.08:
                self.publish(record)
                last_publish = now

        try:
            agent = JudgeAgent(self.providers["Judge"], judge_key, self.models.get("Judge", DEFAULT_MODEL))
            verdict, response = await agent.judge(record, candidates, on_delta=update, on_attempt=start_attempt)
            if "Judge" not in self._tracking:
                record.call_count += response.requests
            if self._pending_retries:
                return
            record.judge = verdict
            record.llm_judge_status = "completed"
            record.llm_judge_error = ""
            record.judge_reasoning, record.judge_preview = response.reasoning, ""
            record.judge_usage, record.judge_latency = response.usage, response.latency
        except asyncio.CancelledError:
            if record.llm_judge_status == "running":
                record.llm_judge_status = "cancelled"
            raise
        except ProviderError as exc:
            record.llm_judge_status = "error"
            record.llm_judge_error = str(exc)
            record.judge_usage, record.judge_latency = exc.usage, exc.latency
            if "Judge" not in self._tracking:
                record.call_count += exc.requests
        except Exception:
            record.llm_judge_status = "error"
            record.llm_judge_error = "裁决暂时失败，所有译文已保留，可重新生成译文后评审。"
        finally:
            if not self._pending_retries:
                self.publish(record)

    async def _run_systemone_judge(self, record, candidates, systemone_key, model):
        try:
            if self.systemone_provider is None:
                raise ProviderError("未初始化 SystemOne 评审服务。", requests=0)
            agent = SystemOneJudgeAgent(
                self.systemone_provider,
                systemone_key,
                model,
            )
            verdict, response = await agent.judge(record, candidates)
            if not self._track_systemone:
                record.call_count += response.requests
            if self._pending_retries:
                return
            record.systemone_judges[model] = verdict
        except asyncio.CancelledError:
            entry = record.systemone_judges.get(model)
            if isinstance(entry, dict) and entry.get("status") == "running":
                entry["status"] = "cancelled"
            raise
        except ProviderError as exc:
            record.systemone_judges[model] = {
                "model": model,
                "status": "error",
                "error": str(exc),
                "usage": exc.usage,
                "latency": exc.latency,
            }
            if not self._track_systemone:
                record.call_count += exc.requests
        except Exception:
            record.systemone_judges[model] = {
                "model": model,
                "status": "error",
                "error": f"SystemOne ({model}) 评审暂时失败，可重试。",
                "usage": {},
                "latency": 0.0,
            }
        finally:
            if not self._pending_retries:
                self.publish(record)

    async def _judge(self, record, judge_key, systemone_key=""):
        candidates = {k: c.text for k, c in record.candidates.items() if c.text.strip()}
        if not candidates:
            record.stage, record.error = "error", "暂时没有可用译文。请检查 API 设置后重试。"
            return
        active = self.judge_config.active_evaluators()
        if not active:
            record.stage, record.error = "completed", ""
            return
        record.stage = "judging"
        record.active_judges = list(active)
        record.error = ""
        if "LLM" in active:
            record.llm_judge_status = "running"
            record.llm_judge_error = ""
        systemone_models = [model for model in active if model != "LLM"]
        for model in systemone_models:
            record.systemone_judges[model] = {"model": model, "status": "running", "error": ""}
        self.publish(record)

        tasks = []
        if "LLM" in active:
            tasks.append(asyncio.create_task(self._run_llm_judge(record, candidates, judge_key)))
        for model in systemone_models:
            tasks.append(asyncio.create_task(self._run_systemone_judge(record, candidates, systemone_key, model)))

        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            cleanup = asyncio.gather(*tasks, return_exceptions=True)
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    pass
            if record.llm_judge_status == "running":
                record.llm_judge_status = "cancelled"
            for entry in record.systemone_judges.values():
                if isinstance(entry, dict) and entry.get("status") == "running":
                    entry["status"] = "cancelled"
            raise

        if self._pending_retries:
            return  # A new candidate was requested; these verdicts are already obsolete.

        has_successful_review = "LLM" in active and record.llm_judge_status == "completed"
        failed = []
        if "LLM" in active and record.llm_judge_status == "error":
            failed.append(("LLM Judge", record.llm_judge_error))
        for model in systemone_models:
            entry = record.systemone_judges.get(model, {})
            if entry.get("status") == "completed":
                has_successful_review = True
            elif entry.get("status") == "error":
                failed.append((model, entry.get("error", "")))

        if has_successful_review:
            record.stage = "completed"
            if failed:
                details = "；".join(f"{name}: {msg}" if msg else name for name, msg in failed)
                record.error = "部分评审未完成：" + details
            else:
                record.error = ""
        else:
            record.stage = "judge_error"
            if len(failed) == 1:
                record.error = failed[0][1] or "裁决暂时失败，所有译文已保留，可重新生成译文后评审。"
            else:
                record.error = "；".join(f"{name}: {msg}" if msg else name for name, msg in failed) or "裁决暂时失败，所有译文已保留，可重新生成译文后评审。"

    async def run(self, record: TranslationRecord, keys: dict, judge_key: str,
                  selected_ids=None, *, systemone_key: str = ""):
        self._started = time.monotonic()
        self._previous_elapsed = record.elapsed
        self._keys = dict(keys)
        self._accept_retries = True
        def track_request():
            self.count_request(record)

        for role in self._tracking:
            self.providers[role].on_request = track_request
        if self._track_systemone:
            self.systemone_provider.on_request = track_request
        self._clear_judgement(record)
        self.publish(record)
        try:
            record.stage = "translating"
            self.publish(record)
            configs = [c for c in record.agents if selected_ids is None or c.id in selected_ids]
            self._candidate_tasks = {c.id: asyncio.create_task(self._translate(record, c, keys.get(c.id, "")))
                                     for c in configs}
            await self._wait_candidates(record)
            await self._judge_current_candidates(record, judge_key, systemone_key)
        except asyncio.CancelledError:
            self._accept_retries = False
            record.stage, record.error = "cancelled", "任务已取消，已完成的译文已保留。"
            await self._cancel_tasks()
            for candidate in record.candidates.values():
                if candidate.status in ("queued", "running"):
                    candidate.status = "cancelled"
        finally:
            self._accept_retries = False
            self._pending_retries.clear()
            self._retry_keys.clear()
            for role in self._tracking:
                self.providers[role].on_request = None
            if self._track_systemone:
                self.systemone_provider.on_request = None
            self.publish(record)
            logging.getLogger("arena").info("Task finished stage=%s calls=%s elapsed=%.2fs", record.stage, record.call_count, record.elapsed)
        return record
