"""SystemOne decision-model judge agent with strictly isolated single-candidate requests."""
import asyncio
import time

from arena.providers.base_provider import ProviderError
from arena.providers.systemone_provider import SystemOneProvider, SystemOneResult
from arena.services.judge_validation import JudgeFormatError, validate_systemone_verdict
from arena.services.systemone_builder import (SCORE_SCALE_MAX, build_single_candidate_questions,
                                            build_single_candidate_state)


def _merge_usage(usages) -> dict:
    total = {}
    for usage in usages:
        if not isinstance(usage, dict):
            continue
        for key, value in usage.items():
            if isinstance(value, int) and not isinstance(value, bool):
                total[key] = total.get(key, 0) + value
    return total


class SystemOneJudgeAgent:
    def __init__(self, provider: SystemOneProvider, key: str, model: str):
        self.provider = provider
        self.key = key
        self.model = model

    async def judge(self, record, candidates: dict[str, str]) -> tuple[dict, SystemOneResult]:
        questions = build_single_candidate_questions(record.target_language)
        started = time.monotonic()
        task_map = {
            key: asyncio.create_task(
                self.provider.decide(
                    key=self.key,
                    model=self.model,
                    state=build_single_candidate_state(record, key, text),
                    questions=questions,
                )
            )
            for key, text in candidates.items()
        }
        try:
            outcomes = await asyncio.gather(*task_map.values(), return_exceptions=True)
        except BaseException:
            for task in task_map.values():
                task.cancel()
            cleanup = asyncio.gather(*task_map.values(), return_exceptions=True)
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    pass
            raise

        wall_latency = time.monotonic() - started
        keys = list(task_map.keys())
        total_requests = 0
        usages = []
        first_error = None
        results = {}
        for key, outcome in zip(keys, outcomes):
            if isinstance(outcome, ProviderError):
                total_requests += outcome.requests
                usages.append(outcome.usage)
                if first_error is None:
                    first_error = outcome
            elif isinstance(outcome, BaseException):
                total_requests += 1
                if first_error is None:
                    first_error = ProviderError(f"SystemOne ({self.model}) 评审失败，可重试。")
            else:
                total_requests += outcome.requests
                usages.append(outcome.usage)
                results[key] = outcome

        total_usage = _merge_usage(usages)
        if first_error is not None:
            raise ProviderError(
                str(first_error),
                requests=total_requests,
                usage=total_usage,
                latency=wall_latency,
            ) from None

        per_candidate_answers = {key: results[key].answers for key in candidates}
        per_candidate_diagnostics = {key: results[key].diagnostics for key in candidates}
        try:
            verdict = validate_systemone_verdict(
                self.model,
                per_candidate_answers,
                candidates,
                scale_max=SCORE_SCALE_MAX,
                per_candidate_diagnostics=per_candidate_diagnostics,
            )
        except JudgeFormatError:
            raise ProviderError(
                f"SystemOne ({self.model}) 返回的决策结果不完整，候选译文已保留。",
                requests=total_requests,
                usage=total_usage,
                latency=wall_latency,
            ) from None
        verdict["usage"] = total_usage
        verdict["latency"] = wall_latency
        return verdict, SystemOneResult(
            model=self.model,
            answers=per_candidate_answers,
            usage=total_usage,
            diagnostics=verdict["diagnostics"],
            latency=wall_latency,
            requests=total_requests,
        )
