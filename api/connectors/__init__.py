import importlib
import os
import pkgutil

from connectors.base import BaseConnector


class ConnectorRegistry:

    def __init__(self):
        self._connectors: dict[str, type[BaseConnector]] = {}

    def register(self, name: str, cls: type[BaseConnector]) -> None:
        if not isinstance(cls, type) or not issubclass(cls, BaseConnector):
            raise TypeError(f"{cls} is not a subclass of BaseConnector")

        abstract = getattr(cls, "__abstractmethods__", frozenset())
        if abstract:
            missing = ", ".join(sorted(abstract))
            raise TypeError(
                f"Cannot register {cls.__name__}: missing required methods: {missing}"
            )

        if name in self._connectors:
            existing = self._connectors[name].__name__
            raise ValueError(
                f"Connector name {name!r} is already registered to {existing}; "
                f"cannot re-register to {cls.__name__}"
            )

        self._connectors[name] = cls

    def get(self, name: str) -> type[BaseConnector]:
        if name not in self._connectors:
            raise KeyError(f"No connector registered with name '{name}'")
        return self._connectors[name]

    def list_all(self) -> dict[str, type[BaseConnector]]:
        return dict(self._connectors)

    def discover(self) -> None:
        package_dir = os.path.dirname(__file__)
        skip = {"__init__", "base", "example"}

        for importer, module_name, is_pkg in pkgutil.iter_modules([package_dir]):
            if module_name in skip:
                continue
            try:
                importlib.import_module(f"connectors.{module_name}")
            except Exception:
                pass


registry = ConnectorRegistry()
