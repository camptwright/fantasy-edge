from fastapi.testclient import TestClient

from src.api.main import app

client = TestClient(app)  # no `with`: the lifespan (database engine) isn't needed


def test_nul_in_query_is_400_not_500():
    response = client.get("/props", params={"sport": "\x00"})
    assert response.status_code == 400


def test_nul_in_path_is_400_not_500():
    assert client.get("/api/v2/fantasy/leagues/%00/view").status_code == 400


def test_ordinary_request_passes_through():
    assert client.get("/props", params={"sport": "nfl"}).status_code != 400
