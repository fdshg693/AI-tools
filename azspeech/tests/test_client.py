import httpx
import pytest

from azspeech_core.client import SpeechApiError, SpeechClient


def make(handler, **kw):
    sleeps = []
    client = SpeechClient(
        key="secret-key",
        region="southeastasia",
        user_agent="azspeech/test",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        **kw,
    )
    return client, sleeps


def test_synthesize_sends_required_headers():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = request.content.decode()
        return httpx.Response(200, content=b"ID3audio")

    client, _ = make(handler)
    assert client.synthesize("<speak/>", "audio-24khz-96kbitrate-mono-mp3") == b"ID3audio"
    assert seen["url"] == "https://southeastasia.tts.speech.microsoft.com/cognitiveservices/v1"
    h = seen["headers"]
    assert h["Ocp-Apim-Subscription-Key"] == "secret-key"
    assert h["Content-Type"] == "application/ssml+xml"
    assert h["X-Microsoft-OutputFormat"] == "audio-24khz-96kbitrate-mono-mp3"
    assert h["User-Agent"] == "azspeech/test"
    assert seen["body"] == "<speak/>"


def test_retries_429_with_retry_after_then_succeeds():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json=[{"ShortName": "x"}])

    client, sleeps = make(handler)
    assert client.list_voices() == [{"ShortName": "x"}]
    assert sleeps == [2.0, 2.0]


def test_gives_up_after_max_retries_on_5xx():
    client, sleeps = make(lambda r: httpx.Response(503), max_retries=2)
    with pytest.raises(SpeechApiError) as exc:
        client.list_voices()
    assert exc.value.status == 503
    assert len(sleeps) == 2


def test_400_body_in_error_without_retry_and_key_not_leaked():
    client, sleeps = make(lambda r: httpx.Response(400, text="SSML parsing error at line 1"))
    with pytest.raises(SpeechApiError) as exc:
        client.synthesize("<bad", "riff-24khz-16bit-mono-pcm")
    assert "SSML parsing error at line 1" in str(exc.value)
    assert "secret-key" not in str(exc.value)
    assert sleeps == []


def test_401_hint():
    client, _ = make(lambda r: httpx.Response(401))
    with pytest.raises(SpeechApiError, match="キーかリージョン"):
        client.list_voices()


def test_transport_error_retried():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, content=b"a")

    client, sleeps = make(handler)
    assert client.synthesize("<speak/>", "f") == b"a"
    assert len(sleeps) == 1


def test_empty_audio_is_error():
    client, _ = make(lambda r: httpx.Response(200, content=b""))
    with pytest.raises(SpeechApiError, match="空"):
        client.synthesize("<speak/>", "f")
