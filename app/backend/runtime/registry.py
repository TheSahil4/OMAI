"""Runtime provider registration and capability discovery."""

from dataclasses import dataclass

from app.backend.runtime.contracts import RuntimeCapability, RuntimeProvider, RuntimeStatus


@dataclass(frozen=True)
class RuntimeRegistration:
    provider: RuntimeProvider
    priority: int = 100
    enabled: bool = True


class RuntimeRegistry:
    def __init__(self) -> None:
        self._registrations: dict[str, RuntimeRegistration] = {}
        self._states: dict[str, RuntimeStatus] = {}
        self._model_mapping: dict[str, str] = {}
        self._active_models: dict[str, str] = {}

    def register(self, provider: RuntimeProvider, *, priority: int = 100, enabled: bool = True) -> None:
        if provider.runtime_id in self._registrations:
            raise ValueError(f"Duplicate runtime ID: {provider.runtime_id}")
        self._registrations[provider.runtime_id] = RuntimeRegistration(provider, priority, enabled)
        self._states[provider.runtime_id] = RuntimeStatus.STOPPED if enabled else RuntimeStatus.DISABLED

    def get(self, runtime_id: str) -> RuntimeProvider:
        try:
            return self._registrations[runtime_id].provider
        except KeyError as exc:
            raise KeyError(f"Unknown runtime: {runtime_id}") from exc

    def configured(self) -> tuple[RuntimeRegistration, ...]:
        return tuple(sorted(self._registrations.values(), key=lambda item: item.priority))

    def enabled(self) -> tuple[RuntimeProvider, ...]:
        return tuple(item.provider for item in self.configured() if item.enabled)

    def set_state(self, runtime_id: str, state: RuntimeStatus) -> None:
        if runtime_id not in self._registrations:
            raise KeyError(f"Unknown runtime: {runtime_id}")
        self._states[runtime_id] = state

    def state(self, runtime_id: str) -> RuntimeStatus:
        return self._states[runtime_id]

    def map_model(self, model_id: str, runtime_id: str) -> None:
        self.get(runtime_id)
        self._model_mapping[model_id] = runtime_id

    def runtime_for_model(self, model_id: str) -> RuntimeProvider | None:
        runtime_id = self._model_mapping.get(model_id)
        return self.get(runtime_id) if runtime_id else None

    def bind_model(self, runtime_id: str, model_id: str) -> None:
        """Persist a verified active-model binding for an application-scoped runtime."""
        self.get(runtime_id)
        self._active_models[runtime_id] = model_id
        self._model_mapping[model_id] = runtime_id

    def clear_model_binding(self, runtime_id: str) -> None:
        self._active_models.pop(runtime_id, None)

    def active_model(self, runtime_id: str) -> str | None:
        self.get(runtime_id)
        return self._active_models.get(runtime_id)

    def find_capability(self, capability: RuntimeCapability) -> tuple[RuntimeProvider, ...]:
        return tuple(provider for provider in self.enabled() if capability in provider.get_capabilities())
