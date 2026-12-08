"""The Qt-facing application facade. All persistent writes stay on the UI thread."""
from __future__ import annotations

import json
import sqlite3
import time
from concurrent.futures import Future
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication

from arena.config import (DEFAULT_PROVIDER, DEFAULT_TARGET_LANGUAGE, PROVIDERS,
                          REQUEST_TIMEOUT, SYSTEMONE_ALLOWED_MODELS, SYSTEMONE_PATH,
                          SYSTEMONE_PROVIDER, SYSTEMONE_ROLE_ID)
from arena.models import (AGENT_IDS, CREDENTIAL_ROLE_IDS, ROLE_IDS, AgentConfig, ApiConfig, JudgePreferences, TranslationRecord,
                          normalize_base_url, valid_model_id)
from arena.notifications import notification_text
from arena.providers import PROVIDER_FACTORIES
from arena.providers.discovery import ApiDiscovery, ApiEndpoint, discover_api, endpoint_candidates
from arena.providers.systemone_provider import SystemOneProvider
from arena.services.security_service import SecurityError, SecurityService
from arena.services.translation_orchestrator import TranslationOrchestrator
from arena.storage.database import Database
from arena.storage.data_directory import DataDirectoryError, relocate_data_directory
from arena.translation_styles import TRANSLATION_STYLES
from arena.worker import AsyncWorker


@dataclass
class _ApiCheck:
    address: str
    key: str = field(repr=False)
    task: Future
    decision_models: tuple[str, ...] | None = None
    result: ApiDiscovery | None = None


class Bridge(QObject):
    stateChanged = Signal()
    toast = Signal(str)
    navigate = Signal(str)
    dataDirectoryChanged = Signal(str)

    def __init__(self, data_dir: Path, resources: Path, *, provider_factory=None,
                 systemone_provider_factory=None, location_file=None):
        super().__init__()
        self.data_dir = data_dir.resolve()
        self.location_file = location_file or self.data_dir / "data-location.json"
        self.db = Database(data_dir / "arena.sqlite3")
        self.security = SecurityService(data_dir / "credentials")
        self.worker = AsyncWorker()
        self.provider_factory = provider_factory
        self.systemone_provider_factory = systemone_provider_factory
        self.worker.recordUpdated.connect(self._on_update)
        self.worker.finished.connect(self._on_finished)
        self.worker.connectionFinished.connect(self._on_connection)
        self.worker.retryDeferred.connect(self._on_retry_deferred)
        self.settings = self.db.settings()
        self.languages = json.loads((resources / "languages.json").read_text(encoding="utf-8"))
        self.draft_agents = [asdict(a) for a in self.settings.agents]
        self.target_language = DEFAULT_TARGET_LANGUAGE
        self.source = ""
        self.record = {}
        self.busy = False
        self._active_retry_roles = set()
        self.connections = {}
        self._api_checks: dict[str, _ApiCheck] = {}
        self._last_saved_stage = None
        self._last_saved_at = 0.0
        self._closed = False
        self._deferred_retries = set()
        self._refresh()

    def _refresh(self):
        history = self.db.history()
        record = dict(self.record)
        if record:
            record["error"] = notification_text(record.get("error", ""))
            if record.get("llm_judge_error"):
                record["llm_judge_error"] = notification_text(record["llm_judge_error"])
            if isinstance(record.get("systemone_judges"), dict):
                record["systemone_judges"] = {
                    key: {**item, "error": notification_text(item.get("error", ""))}
                    for key, item in record["systemone_judges"].items()
                    if isinstance(item, dict)
                }
            record["candidates"] = {
                key: {**item, "error": notification_text(item.get("error", ""))}
                for key, item in record.get("candidates", {}).items()
            }
        systemone_base_url = self.settings.judge.systemone_base_url
        credentials = self.security.snapshot(self.settings.api, systemone_base_url)
        self._state = {
            "settings": self.settings.to_dict(), "agents": self.draft_agents,
            "translationStyles": [{"value": value, "label": label} for value, (label, _) in TRANSLATION_STYLES.items()],
            "languages": self.languages,
            "targetLanguage": self.target_language,
            "source": self.source, "record": record, "busy": self.busy,
            "history": history,
            "api": {role: {"provider": config.provider, "providerName": PROVIDERS[config.provider],
                           "baseUrl": config.base_url, "model": config.model, "availableModels": config.available_models}
                    for role, config in self.settings.api.items()},
            "judgePreferences": asdict(self.settings.judge),
            "enabledJudges": self.settings.judge.active_evaluators(),
            "systemOne": {
                "baseUrl": systemone_base_url,
                "endpoint": systemone_base_url + SYSTEMONE_PATH if systemone_base_url else "",
                "provider": SYSTEMONE_PROVIDER,
                "allowedModels": list(SYSTEMONE_ALLOWED_MODELS),
                "credential": credentials[SYSTEMONE_ROLE_ID],
                "connection": self.connections.get(SYSTEMONE_ROLE_ID, {"status": "", "message": ""}),
            },
            "credentials": credentials, "connections": self.connections,
            "dataDir": str(self.data_dir), "dataDirUrl": QUrl.fromLocalFile(str(self.data_dir)).toString(),
            "connecting": any(item.get("status") == "running" for item in self.connections.values()),
        }
        self.stateChanged.emit()

    def _notify(self, message):
        self.toast.emit(notification_text(message))

    @Property("QVariantMap", notify=stateChanged)
    def state(self):
        return self._state

    @Slot(str)
    def setSource(self, value):
        if not self.busy:
            self.source = value
            # Keystrokes need not rebuild every history row or write SQLite.
            self._state["source"] = value
            if self.record and value != self.record.get("source"):
                self.record = {}
                self._refresh()

    @Slot(str)
    def setTargetLanguage(self, code):
        if self.busy or code not in {l["code"] for l in self.languages}:
            return
        self.target_language = code
        if self.record and code != self.record.get("target_language"):
            self.record = {}
        self._refresh()

    @Slot(str, str, str)
    def setAgent(self, agent_id, field, encoded):
        if self.busy:
            return
        try:
            for index, current in enumerate(self.draft_agents):
                if current["id"] == agent_id:
                    data = dict(current)
                    if field == "id" or field not in current:
                        return
                    data[field] = json.loads(encoded)
                    self.draft_agents[index] = asdict(AgentConfig.from_dict(data))
                    break
            # Defaults are updated explicitly from the current working configuration.
            self.settings.agents = [AgentConfig.from_dict(a) for a in self.draft_agents]
            self.db.save_settings(self.settings)
            self._refresh()
        except (ValueError, TypeError):
            self._notify("设置值无效。")

    def _save_api_config(self, name, config):
        updated = replace(self.settings, api={**self.settings.api, name: config})
        self.db.save_settings(updated)
        self.settings = updated

    def _save_judge_preferences(self, judge_prefs: JudgePreferences) -> bool:
        updated = replace(self.settings, judge=judge_prefs)
        try:
            self.db.save_settings(updated)
        except (sqlite3.Error, OSError):
            self._notify("无法保存评审设置，请检查数据目录权限。")
            return False
        self.settings = updated
        self._refresh()
        return True

    @Slot(bool)
    def setLlmJudgeEnabled(self, enabled):
        self._save_judge_preferences(replace(self.settings.judge, llm_enabled=bool(enabled)))

    @Slot(bool)
    def setSystemOneEnabled(self, enabled):
        self._save_judge_preferences(replace(self.settings.judge, systemone_enabled=bool(enabled)))

    def setSystemOneModelEnabled(self, model, enabled):
        if model not in SYSTEMONE_ALLOWED_MODELS:
            return
        current = set(self.settings.judge.systemone_models)
        if enabled:
            current.add(model)
        else:
            current.discard(model)
        ordered = [m for m in SYSTEMONE_ALLOWED_MODELS if m in current]
        self._save_judge_preferences(replace(self.settings.judge, systemone_models=ordered))

    @Slot(str, result=bool)
    def clearApiConfig(self, name):
        if name not in CREDENTIAL_ROLE_IDS:
            return False
        if name == SYSTEMONE_ROLE_ID:
            cleared = replace(self.settings.judge, systemone_base_url="", systemone_models=[])
            updated = replace(self.settings, judge=cleared)
        else:
            updated = replace(self.settings, api={**self.settings.api, name: ApiConfig(cleared=True)})
        try:
            with self.security.clear_role(name):
                self.db.save_settings(updated)
        except (SecurityError, sqlite3.Error, OSError):
            self._notify("无法清空接口设置，请检查数据目录权限。")
            return False
        self.settings = updated
        self._discard_api_check(name)
        self._mark_api_saved(name, "本栏 API 设置已清空。")
        return True

    def _api_endpoint(self, name):
        if name == SYSTEMONE_ROLE_ID:
            return ApiEndpoint(SYSTEMONE_PROVIDER, self.settings.judge.systemone_base_url)
        config = self.settings.api[name]
        return ApiEndpoint(config.provider, config.base_url)

    def _key(self, name):
        endpoint = self._api_endpoint(name)
        return self.security.get(name, endpoint.provider, endpoint.base_url) if endpoint.base_url else ""

    def _provider(self, name):
        config = self.settings.api[name]
        return self._make_provider(config.provider, config.base_url, REQUEST_TIMEOUT)

    def _make_provider(self, provider, base_url, timeout):
        factory = self.provider_factory or PROVIDER_FACTORIES[provider]
        return factory(timeout, base_url=base_url)

    def _make_systemone_provider(self, timeout, base_url):
        factory = self.systemone_provider_factory or SystemOneProvider
        return factory(timeout, base_url=base_url)

    def _systemone_key(self):
        return self._key(SYSTEMONE_ROLE_ID)

    @Slot(str, result=bool)
    def deleteKey(self, name):
        if name not in CREDENTIAL_ROLE_IDS:
            return False
        endpoint = self._api_endpoint(name)
        if not endpoint.base_url:
            return False
        try:
            self.security.delete(name, endpoint.provider, endpoint.base_url)
        except (SecurityError, OSError):
            self._notify("无法删除凭据。")
            return False
        self._discard_api_check(name)
        self._mark_api_saved(name, "API Key 已清空。")
        return True

    @Slot()
    def deleteSystemOneKey(self):
        self.deleteKey(SYSTEMONE_ROLE_ID)

    @Slot(str)
    def connectSystemOne(self, key):
        self.connectApi(SYSTEMONE_ROLE_ID, self._state["systemOne"]["endpoint"], key, "")

    @Slot(str, str, str, str)
    @Slot(str, str, str, str, "QVariantList")
    def connectApi(self, name, address, key, model, decision_models=None):
        if name not in CREDENTIAL_ROLE_IDS or self.connections.get(name, {}).get("status") == "running":
            return
        preferred = self._api_endpoint(name)
        model = model.strip()
        if model and not valid_model_id(model):
            self._notify("模型 ID 格式无效，请检查输入。")
            return
        entered_address = address.strip()
        selected_models = None
        try:
            systemone = name == SYSTEMONE_ROLE_ID
            address = normalize_base_url(preferred.provider, address, strip_endpoint=systemone)
            if not address:
                self._notify("请输入 Base URL。")
                return
            key = self.security.validate_key(key) if key.strip() else ""
            if systemone:
                endpoint = ApiEndpoint(SYSTEMONE_PROVIDER, address)
                effective_key = key or self.security.get(name, endpoint.provider, endpoint.base_url)
                if not effective_key:
                    self._notify("请输入 SystemOne 的 API Key。")
                    return
                selected_models = self._systemone_models(decision_models)
                targets = list(selected_models) or ["d3"]

                async def test_connection():
                    provider = self._make_systemone_provider(REQUEST_TIMEOUT, endpoint.base_url)
                    tested = await provider.test_connection(effective_key, targets)
                    return ApiDiscovery(endpoint, tested)
            else:
                endpoints = endpoint_candidates(address, preferred)
                keys = {item: key or self.security.get(name, item.provider, item.base_url) for item in endpoints}
                saved_model = self.settings.api[name].model
                model_hints = {item: model or (saved_model if item == preferred else "") for item in endpoints}

                async def test_connection():
                    return await discover_api(endpoints, keys, model_hints, self._make_provider)
        except (SecurityError, ValueError) as exc:
            self._notify(str(exc))
            return
        self._start_api_check(name, entered_address, key, test_connection, selected_models)

    def _systemone_models(self, models):
        models = self.settings.judge.systemone_models if models is None else models
        return tuple(model for model in SYSTEMONE_ALLOWED_MODELS if model in models)

    def _start_api_check(self, name, address, key, test_connection, decision_models):
        check_id = uuid4().hex
        task = self.worker.discover(name, check_id, test_connection)
        self._api_checks[name] = _ApiCheck(address, key, task, decision_models=decision_models)
        self.connections[name] = {"checkId": check_id, "status": "running", "message": "正在测试接口…"}
        self._refresh()

    def _discard_api_check(self, name):
        connection = self.connections.get(name)
        if not connection or connection["status"] == "success":
            return False
        del self.connections[name]
        check = self._api_checks.pop(name, None)
        if check is not None:
            check.task.cancel()
        return True

    @Slot()
    @Slot(str)
    def discardApiChecks(self, name=None):
        roles = (name,) if name is not None else tuple(self.connections)
        discarded = [self._discard_api_check(role) for role in roles]
        if any(discarded):
            self._refresh()

    @Slot(str, str, str, str, result=bool)
    @Slot(str, str, str, str, "QVariantList", result=bool)
    def applyApi(self, name, address, key, model, decision_models=None):
        if name not in CREDENTIAL_ROLE_IDS:
            return False
        address, key, model = address.strip(), key.strip(), model.strip()
        check = self._api_checks.get(name)
        if not check or not check.result or address != check.address or key != check.key:
            self._notify("请测试当前配置后再应用。")
            return False
        discovery = check.result
        try:
            if name == SYSTEMONE_ROLE_ID:
                models = self._systemone_models(decision_models)
                if models != check.decision_models:
                    self._notify("请测试当前配置后再应用。")
                    return False
                base_url = discovery.endpoint.base_url
                prefs = replace(self.settings.judge, systemone_base_url=base_url, systemone_models=list(models))
                updated = replace(self.settings, judge=prefs)
                with self.security.replace_key(name, key, SYSTEMONE_PROVIDER, base_url):
                    self.db.save_settings(updated)
                self.settings = updated
            else:
                if not valid_model_id(model):
                    self._notify("请输入有效的模型 ID 后再应用。")
                    return False
                if model != discovery.model:
                    self._notify("请测试当前配置后再应用。")
                    return False
                self._save_discovered_api(name, discovery, model, key)
        except SecurityError as exc:
            self._notify(str(exc))
            return False
        except (sqlite3.Error, OSError):
            self._notify("无法保存接口设置，请检查数据目录权限。")
            return False
        self._mark_api_saved(name, "接口设置已保存。")
        return True

    def _mark_api_saved(self, name, message):
        check_id = self.connections.get(name, {}).get("checkId", "")
        self._api_checks.pop(name, None)
        self.connections[name] = {"checkId": check_id, "status": "success", "message": notification_text(message)}
        self._refresh()

    def _save_discovered_api(self, name, result, model, key):
        endpoint = result.endpoint
        provider, base_url = endpoint.provider, endpoint.base_url
        config = self.settings.api[name]
        base_urls = dict(config.base_urls)
        if provider != DEFAULT_PROVIDER:
            base_urls[provider] = base_url
        models = {**config.models, provider: model}
        updated = replace(config, provider=provider, base_urls=base_urls, models=models,
                          available_models=result.models, cleared=False)
        with self.security.replace_key(name, key, provider, base_url):
            self._save_api_config(name, updated)

    @Slot(str, str, object, str)
    def _on_connection(self, name, check_id, result, message):
        connection = self.connections.get(name, {})
        if self._closed or connection.get("checkId") != check_id or connection.get("status") != "running":
            return
        check = self._api_checks[name]
        connection = {"checkId": check_id, "status": "verified"}
        if result is None:
            connection["status"] = "error"
            message = (message.replace("API 格式、", "")
                       .replace("OpenAI 兼容接口", "接口")
                       .replace("Anthropic 兼容接口", "接口")
                       .replace("无法识别 API", "接口测试未通过"))
        else:
            check.result = result
            if name == SYSTEMONE_ROLE_ID:
                message = f"测试通过（{'、'.join(result.models)}），请点击「应用」保存。"
            else:
                connection.update(model=result.model, models=result.models)
                message = "测试通过，请点击「应用」保存。" if result.model else "接口已连接，请选择或输入模型后再次测试。"
        if connection["status"] != "verified":
            del self._api_checks[name]
        connection["message"] = notification_text(message)
        self.connections[name] = connection
        self._refresh()

    def _launch(self, record, selected=None):
        if self.busy:
            return
        needed = selected or AGENT_IDS
        judge_cfg = self.settings.judge
        active_judges = judge_cfg.active_evaluators()
        if judge_cfg.systemone_enabled and not active_judges:
            self._notify("请在设置中为 SystemOne 选择判别模型并应用。")
            self.navigate.emit("settings")
            return
        uses_llm = "LLM" in active_judges
        uses_systemone = any(item != "LLM" for item in active_judges)
        try:
            keys = {name: self._key(name) for name in needed}
            judge_key = self._key("Judge") if uses_llm else ""
            systemone_key = self._systemone_key() if uses_systemone else ""
        except SecurityError as exc:
            self._notify(str(exc))
            self.navigate.emit("settings")
            return
        if not any(self.settings.api[name].is_ready(bool(key)) for name, key in keys.items()):
            self._notify("请在设置中为译者配置接口、模型和所需凭据。")
            self.navigate.emit("settings")
            return
        if uses_llm and not self.settings.api["Judge"].is_ready(bool(judge_key)):
            self._notify("请在设置中配置 LLM Judge 的接口、模型和所需凭据。")
            self.navigate.emit("settings")
            return
        if uses_systemone and not judge_cfg.systemone_base_url:
            self._notify("请在设置中为 SystemOne 填写 Base URL。")
            self.navigate.emit("settings")
            return
        if uses_systemone and not systemone_key:
            self._notify("请在设置中配置 AMD Token Factory (SystemOne) 的 API Key。")
            self.navigate.emit("settings")
            return
        providers = {name: self._provider(name) for name in AGENT_IDS}
        if uses_llm:
            providers["Judge"] = self._provider("Judge")
        models = {name: config.model for name, config in self.settings.api.items()}
        systemone_provider = self._make_systemone_provider(REQUEST_TIMEOUT, judge_cfg.systemone_base_url) if uses_systemone else None
        # In-run retries use the same endpoints, models and keys even if Settings change.
        for name in AGENT_IDS:
            if name not in keys:
                try:
                    keys[name] = self._key(name)
                except SecurityError:
                    continue
        self._active_retry_roles = {name for name, key in keys.items() if self.settings.api[name].is_ready(bool(key))}
        orchestrator = TranslationOrchestrator(
            providers,
            self.worker.recordUpdated.emit,
            models=models,
            judge_config=judge_cfg,
            systemone_provider=systemone_provider,
        )
        self.busy = True
        self._last_saved_stage = None
        self.record = record.to_dict()
        self._refresh()
        self.worker.start(
            orchestrator.run(record, keys, judge_key, selected_ids=selected, systemone_key=systemone_key),
            retry_handler=orchestrator.request_retry,
            record_id=record.id,
        )

    @Slot()
    def translate(self):
        if self.busy:
            self._deferred_retries.clear()
            self.worker.cancel()
            return
        if not self.source.strip():
            self._notify("先输入需要翻译的原文。")
            return
        if len(self.source) > 100000:
            self._notify("原文过长，请拆分为较短的段落")
            return
        record = TranslationRecord(self.source, self.target_language,
            [AgentConfig.from_dict(a) for a in self.draft_agents])
        self._launch(record)

    @Slot(str)
    def regenerate(self, agent_id):
        if not self.record or agent_id not in AGENT_IDS:
            return
        if self.busy:
            if agent_id not in self._active_retry_roles:
                self._notify("当前翻译启动时，Agent " + agent_id + " 尚未配置接口。")
                return
            self.worker.regenerate(agent_id, self.record["id"])
            return
        record = TranslationRecord.from_dict(self.record)
        index = AGENT_IDS.index(agent_id)
        record.agents[index] = AgentConfig.from_dict(self.draft_agents[index])
        self._launch(record, [agent_id])

    @Slot(str, str)
    def _on_retry_deferred(self, agent_id, record_id):
        if self._closed or self.record.get("id") != record_id:
            return
        if self.busy:
            self._deferred_retries.add(agent_id)
        else:
            self.regenerate(agent_id)

    @Slot()
    def cancel(self):
        if self.busy:
            self._deferred_retries.clear()
            self.worker.cancel()

    @Slot(object)
    def _on_update(self, record):
        if self._closed:
            return
        self.record = record
        # Coalesce token updates while saving every stage/status boundary immediately.
        signature = (
            record.get("stage"),
            record.get("llm_judge_status"),
            tuple((key, item.get("status")) for key, item in record.get("systemone_judges", {}).items() if isinstance(item, dict)),
            tuple((key, item.get("status")) for key, item in record.get("candidates", {}).items()),
        )
        now = time.monotonic()
        if signature != self._last_saved_stage or now - self._last_saved_at >= 0.5:
            self.db.save_record(record)
            self._last_saved_stage, self._last_saved_at = signature, now
        self._refresh()

    @Slot(object)
    def _on_finished(self, record):
        if self._closed:
            return
        self.record, self.busy = record, False
        self.db.save_record(record)
        self._refresh()
        deferred, self._deferred_retries = self._deferred_retries, set()
        if deferred and record["stage"] != "cancelled":
            next_record = TranslationRecord.from_dict(record)
            for index, config in enumerate(next_record.agents):
                if config.id in deferred:
                    next_record.agents[index] = AgentConfig.from_dict(self.draft_agents[index])
            self._launch(next_record, selected=list(deferred))

    @Slot()
    def newTranslation(self):
        if self.busy:
            self._notify("请先取消当前翻译。")
            return
        self.source, self.record = "", {}
        self.target_language = DEFAULT_TARGET_LANGUAGE
        self.draft_agents = [asdict(a) for a in self.settings.agents]
        self._refresh()
        self.navigate.emit("arena")

    @Slot(str)
    def restoreHistory(self, record_id):
        if self.busy:
            self._notify("请先取消当前翻译。")
            return
        value = self.db.record(record_id)
        if value:
            self.record = value
            self.source = value["source"]
            self.target_language = value["target_language"]
            self.draft_agents = value["agents"]
            if value["stage"] in ("translating", "judging", "ready"):
                self.record["stage"] = "interrupted"
                self.record["error"] = "上次任务中断，已恢复当时结果。可以重新翻译或单独重试。"
                for c in self.record["candidates"].values():
                    if c["status"] in ("running", "queued"):
                        c["status"] = "cancelled"
                if self.record.get("llm_judge_status") == "running":
                    self.record["llm_judge_status"] = "cancelled"
                for entry in self.record.get("systemone_judges", {}).values():
                    if isinstance(entry, dict) and entry.get("status") == "running":
                        entry["status"] = "cancelled"
            self._refresh()
            self.navigate.emit("arena")

    @Slot("QVariantList", result=bool)
    def deleteHistoryBatch(self, record_ids):
        if self.busy:
            return False
        ids = list(dict.fromkeys(value for value in record_ids if isinstance(value, str) and value))
        if not ids:
            return False
        try:
            self.db.delete_records(ids)
        except (sqlite3.Error, OSError):
            self._notify("无法删除翻译记录，请稍后重试。")
            return False
        if self.record.get("id") in ids:
            self.record = {}
        self._refresh()
        return True

    @Slot(str)
    def copyText(self, value):
        QGuiApplication.clipboard().setText(value)
        self._notify("已复制。")

    @Slot()
    def openDataDirectory(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.data_dir))):
            self._notify("无法打开文件夹，请检查该目录是否可访问。")

    @Slot(str)
    def setDataDirectory(self, value):
        if self.busy or any(item.get("status") == "running" for item in self.connections.values()):
            self._notify("请等待当前任务完成，再修改数据位置。")
            return
        value = value.strip()
        url = QUrl(value)
        target = Path(url.toLocalFile() if url.isLocalFile() else value).expanduser()
        if not value or not target.is_absolute():
            self._notify("请输入文件夹的完整路径。")
            return
        if target.resolve() == self.data_dir:
            return
        try:
            replacement = relocate_data_directory(self.db, self.data_dir, target, self.location_file)
        except DataDirectoryError as exc:
            self._notify(str(exc))
            return
        except (OSError, ValueError, sqlite3.Error):
            self._notify("无法修改数据位置，现有数据未改变。请检查文件夹权限。")
            return
        previous = self.db
        self.db, self.data_dir = replacement, target.resolve()
        self.security.directory = self.data_dir / "credentials"
        self.security.directory.mkdir(exist_ok=True)
        previous.close()
        self.dataDirectoryChanged.emit(str(self.data_dir))
        self._refresh()
        self._notify("数据位置已更新。")

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.worker.shutdown()
        self._api_checks.clear()
        if self.busy and self.record:
            self.record["stage"] = "interrupted"
            self.db.save_record(self.record)
        self.db.close()
