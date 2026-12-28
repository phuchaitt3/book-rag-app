"""What compose.hosted.yaml must never take over from the local stack (#23).

It is a layer over compose.yaml, so a port, password or service added there reaches the hosted copy
too. These tests read the combined configuration, as Docker Compose will run it.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[1]
FILES = ["compose.yaml", "compose.ollama.yaml", "compose.hosted.yaml"]
SECRETS = {
    "POSTGRES_PASSWORD": "test-database-password",
    "BETTER_AUTH_SECRET": "test-cookie-secret",
    "LLM_API_KEY": "test-answer-key",
    "CLOUDFLARE_API_TOKEN": "test-embedding-key",
}
SETTINGS = {
    **SECRETS,
    "SITE_DOMAIN": "books.example",
    "CLOUDFLARE_ACCOUNT_ID": "test-account",
    "ALERT_PING_URL": "https://messages.example/test-alerts",
}
ONE_SHOT = {"migrate", "auth-migrate", "ollama-pull"}

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs Docker Compose")


def render(settings: dict[str, str], *options: str) -> subprocess.CompletedProcess[str]:
    # A clean environment and no .env file: a developer's own settings must not decide the result.
    keep = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "PROGRAMFILES", "PROGRAMDATA", "APPDATA")
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    files = [part for name in FILES for part in ("-f", name)]
    return subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            os.devnull,
            *files,
            *options,
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env={**env, **settings},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture(scope="module")
def services() -> dict[str, Any]:
    result = render(SETTINGS)
    assert result.returncode == 0, result.stderr
    found: dict[str, Any] = json.loads(result.stdout)["services"]
    return found


def test_only_the_proxy_can_be_reached(services: dict[str, Any]) -> None:
    assert [name for name, s in services.items() if s.get("ports")] == ["proxy"]
    assert not [name for name, s in services.items() if s.get("network_mode") == "host"]
    # Forgetting the bind address leaves the site closed, not open.
    assert {p["host_ip"] for p in services["proxy"]["ports"]} == {"127.0.0.1"}


def test_the_proxy_does_not_share_a_network_with_the_stores(services: dict[str, Any]) -> None:
    networks = {name: set(s.get("networks") or {}) for name, s in services.items()}
    reachable = {name for name, nets in networks.items() if nets & networks["proxy"]}
    assert reachable == {"proxy", "web", "api"}


def test_no_public_password_is_left(services: dict[str, Any]) -> None:
    text = json.dumps(services)
    assert "bookrag:bookrag@" not in text
    assert "local-only-secret" not in text
    assert services["db"]["environment"]["POSTGRES_PASSWORD"] == SECRETS["POSTGRES_PASSWORD"]
    for name, service in services.items():
        url = service.get("environment", {}).get("DATABASE_URL")
        assert url is None or SECRETS["POSTGRES_PASSWORD"] in url, name


def test_each_secret_reaches_only_the_services_that_use_it(services: dict[str, Any]) -> None:
    def holders(value: str) -> set[str]:
        return {name for name, s in services.items() if value in json.dumps(s)}

    assert holders(SECRETS["LLM_API_KEY"]) == {"api"}
    assert holders(SECRETS["CLOUDFLARE_API_TOKEN"]) == {"api", "worker"}
    assert holders(SECRETS["BETTER_AUTH_SECRET"]) == {"web", "auth-migrate"}
    # Whoever has this address can report that all is well.
    assert holders(SETTINGS["ALERT_PING_URL"]) == {"alerts"}


def test_the_backup_settings_reach_only_the_backup() -> None:
    names = ("LOCK_KEY", "PING_URL", "S3_ACCESS_KEY", "S3_SECRET_KEY")
    settings = {f"BACKUP_{name}": f"test-{name}" for name in names}
    # Without them, and without the profile, the app starts and this container does not.
    assert "backup" not in json.loads(render(SETTINGS).stdout)["services"]
    result = render({**SETTINGS, **settings}, "--profile", "backup")
    assert result.returncode == 0, result.stderr
    found = json.loads(result.stdout)["services"]
    for value in settings.values():
        assert {name for name, s in found.items() if value in json.dumps(s)} == {"backup"}
    # The other way round: it holds none of the app's secrets, and nothing reaches it from outside.
    assert not [value for value in SECRETS.values() if value in json.dumps(found["backup"])]
    assert not found["backup"].get("ports")


def test_production_settings(services: dict[str, Any]) -> None:
    assert services["api"]["environment"]["ENVIRONMENT"] == "production"
    assert services["web"]["environment"]["AUTH_SIGN_UP"] == "closed"
    assert services["web"]["build"]["target"] == "hosted"
    # 512, the app's default, cut off 3 of 24 answers of the hosted model (#168).
    assert services["api"]["environment"]["LLM_MAX_TOKENS"] == "2048"


def test_the_alert_rules_are_evaluated_and_have_something_to_count(
    services: dict[str, Any],
) -> None:
    # The same Prometheus and rules as the local stack, with its data kept.
    mounted = {v["target"] for v in services["prometheus"]["volumes"]}
    assert mounted == {
        "/etc/prometheus/prometheus.yml",
        "/etc/prometheus/alerts.yml",
        "/prometheus",
    }
    assert "/readyz" in " ".join(services["api"]["healthcheck"]["test"])


def test_every_lasting_service_restarts_and_limits_its_logs(services: dict[str, Any]) -> None:
    for name, service in services.items():
        assert service["logging"]["options"]["max-size"], name
        if name not in ONE_SHOT:
            assert service.get("restart") == "unless-stopped", name


@pytest.mark.parametrize("missing", SETTINGS)
def test_a_missing_setting_stops_the_start(missing: str) -> None:
    result = render({k: v for k, v in SETTINGS.items() if k != missing})
    assert result.returncode != 0
    assert missing in result.stderr
