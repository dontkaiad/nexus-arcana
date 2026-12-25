"""A second run of the Atelier's consumers on the API executor (#562): `python -m pytest -p tests.atelier_api_plugin <files>`.
The default executor of every test becomes the API one over the fake module API; a test that sets its own keeps it."""
import pytest

@pytest.fixture(autouse=True)
def _api_everywhere(monkeypatch, tmp_path):
    from core import atelier
    from core.atelier.api import ApiAtelier
    from tests import _atelier_fake as F
    monkeypatch.setattr(F, "OWNER", F.OWNER)
    fake = F.FakeAtelier()

    class AnyOwner(ApiAtelier):
        def _mine(self, user_id):
            F.OWNER = user_id
            return bool(user_id)

    import core.config
    monkeypatch.setattr(core.config.config, "atelier_backend", "api", raising=False)
    # this run is about the consumers; the old routes stay open for their own tests (closing them: test_atelier_moved.py)
    from miniapp.backend import atelier_page
    monkeypatch.setattr(atelier_page, "moved", lambda: False)
    atelier.set_gateway(AnyOwner("http://atelier.test", F.READ, F.WRITE, "any", transport=fake.transport))
    yield
    atelier.set_gateway(None)
