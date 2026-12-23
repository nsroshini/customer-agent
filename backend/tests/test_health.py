from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app

client = TestClient(app)


def test_liveness() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_with_working_database() -> None:
    response = client.get("/api/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "knowledge_base": "ok"}


def test_readiness_reports_503_when_database_fails() -> None:
    class BrokenSession(Session):
        def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            raise RuntimeError("simulated database failure")

    app.dependency_overrides[get_db] = lambda: BrokenSession()
    try:
        response = client.get("/api/health/ready")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    # The internal error message must not leak to the client.
    assert "simulated" not in response.text
    assert response.json() == {
        "status": "unavailable",
        "database": "error",
        "knowledge_base": "ok",
    }
