import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def no_real_env(monkeypatch):
    """Never read the project's .env in tests: on the NAS it holds real settings."""
    monkeypatch.setattr("settings.load_dotenv", lambda *a, **k: None)
    # The container sets VAULT_DIR to the live Obsidian vault; tests (run by heal.py there) must not write to it.
    monkeypatch.delenv("VAULT_DIR", raising=False)
    # The container also points at the shared NAS browser. It cannot reach a test's local web server (the end to end
    # test failed there, and with it every self repair's test gate), and no test may load a real site through it.
    monkeypatch.delenv("PLAYWRIGHT_WS_URL", raising=False)
    # The schedule PDF is fetched once per process in production; tests use the rule unless they load a schedule themselves.
    monkeypatch.setattr("scrapers.coe.ensure_schedule", lambda *a, **k: None)
    monkeypatch.setattr("pipeline.ensure_schedule", lambda *a, **k: None, raising=False)


@pytest.fixture(autouse=True)
def no_real_site(monkeypatch, tmp_path):
    """No test asks a real site: the plain client is offline and the browser fails the test. On 2027-01-01 a test that stubbed only the
    plain client opened Sgcarmart for real in the browser and was answered with a challenge page. What the route
    remembers about hosts goes to a temp file, never to the live data/cache/source_state.json."""
    import httpx
    from scrapers.base import BaseScraper

    def check(url, offline=None):
        host = httpx.URL(url).host
        if host not in ("127.0.0.1", "localhost") and not host.endswith(".example"):
            if offline:
                raise httpx.ConnectError("offline test", request=offline)
            pytest.fail(f"a test asked the real site {host}")

    send = httpx.HTTPTransport.handle_request
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, q: check(q.url, q) or send(self, q))
    for name in ("fetch_rendered", "fetch_download"):
        real = getattr(BaseScraper, name)
        monkeypatch.setattr(BaseScraper, name, lambda self, url, *a, _real=real, **k: check(url) or _real(self, url, *a, **k))
    monkeypatch.setattr(BaseScraper, "_state_path", lambda self: (
        self.cache_root.parent if tmp_path in self.cache_root.parents else tmp_path) / "source_state.json")


@pytest.fixture
def cfg(tmp_path):
    with open(ROOT / "config.yaml", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    # Tests never call the real Claude CLI. Tests that exercise the AI path enable it and mock it.
    data.setdefault("ai", {})["enabled"] = False
    data["ai"]["command"] = "claude"   # the deployed command may be a wrapper (Ollama stand-in); tests assert the plain CLI
    # The suite also runs in the live folder (after a deploy, or by heal.py): a test must never read the live day cache
    # or write source_state.json beside it, where a made up block would stop the real run.
    data["general"]["cache_dir"] = str(tmp_path / "cache")
    return data


@pytest.fixture
def tmp_config(tmp_path, cfg):
    """A copy of config.yaml whose database, cache and logs point at a temp directory."""
    cfg["general"]["db_path"] = str(tmp_path / "cars.db")
    cfg["general"]["cache_dir"] = str(tmp_path / "cache")
    cfg["general"]["log_dir"] = str(tmp_path / "logs")
    cfg["site"]["output"] = str(tmp_path / "site" / "data.json")
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path
