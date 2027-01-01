import time

from app.bootstrap import bootstrap
from app.config import settings
from app.worker import drain_queued


def main() -> None:
    bootstrap()
    tenants = [
        pair.split(":", 1)[0].strip()
        for pair in settings.rag_bootstrap_tenants.split(",")
        if pair.strip()
    ]
    while True:
        worked = 0
        for tenant_id in tenants:
            worked += drain_queued(tenant_id)
        if worked == 0:
            time.sleep(1)


if __name__ == "__main__":
    main()
