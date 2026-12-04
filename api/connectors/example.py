from datetime import datetime

from connectors.base import (
    BaseConnector,
    ConnectionResult,
    PushResult,
    SyncResult,
)


class ExampleConnector(BaseConnector):

    def sync_orders(self, since: datetime) -> SyncResult:
        return SyncResult(success=True, records_synced=0)

    def sync_items(self, since: datetime) -> SyncResult:
        return SyncResult(success=True, records_synced=0)

    def sync_inventory(self, since: datetime) -> SyncResult:
        return SyncResult(success=True, records_synced=0)

    def push_fulfillment(self, order_id: str, tracking: str, carrier: str) -> PushResult:
        return PushResult(success=True, external_id=None)

    def test_connection(self) -> ConnectionResult:
        return ConnectionResult(connected=True, message="Example connector - no real connection")

    def get_config_schema(self) -> dict:
        return {
            "api_key": {
                "type": "string",
                "required": True,
                "label": "API Key",
                "description": "Your API authentication key",
            },
            "base_url": {
                "type": "string",
                "required": True,
                "label": "Base URL",
                "description": "API endpoint URL (e.g. https://api.example.com)",
            },
        }

    def get_capabilities(self) -> list[str]:
        return ["sync_orders", "sync_items", "sync_inventory", "push_fulfillment"]


from connectors import registry as _registry
_registry.register("example", ExampleConnector)
