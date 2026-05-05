from dataclasses import dataclass
from datetime import datetime, timezone

from app.models.domain import Provider, ProviderStatus, ProviderType
from app.services.esxi_provider import test_esxi_connection
from app.services.proxmox_provider import test_proxmox_connection


@dataclass(frozen=True)
class ProviderConnectionResult:
    success: bool
    message: str


def test_provider_connection(provider: Provider) -> ProviderConnectionResult:
    if provider.type == ProviderType.esxi:
        success, message = test_esxi_connection(
            host=provider.host,
            port=provider.port,
            username=provider.username,
            password=provider.password,
        )
    elif provider.type == ProviderType.proxmox:
        success, message = test_proxmox_connection(
            host=provider.host,
            port=provider.port,
            username=provider.username,
            password=provider.password,
            api_token_id=provider.api_token_id,
            api_token_secret=provider.api_token_secret,
        )
    else:
        success = False
        message = "Type de provider non supporté."

    provider.last_status = ProviderStatus.success if success else ProviderStatus.failed
    provider.last_error = None if success else message
    provider.last_checked_at = datetime.now(timezone.utc)
    return ProviderConnectionResult(success=success, message=message)
