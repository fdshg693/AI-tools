from unittest.mock import Mock

from model_select.fetch import MODEL_AUTHORS, MODELS_URL, fetch_models


def test_fetch_models_requests_intelligence_index_filter(monkeypatch):
    response = Mock()
    response.json.return_value = {"data": [{"id": "openai/example"}]}
    get = Mock(return_value=response)
    monkeypatch.setattr("model_select.fetch.requests.get", get)

    assert fetch_models(50) == [{"id": "openai/example"}]
    get.assert_called_once_with(
        MODELS_URL,
        params={"model_authors": MODEL_AUTHORS, "min_intelligence_index": 50},
        timeout=30,
    )
    response.raise_for_status.assert_called_once_with()
