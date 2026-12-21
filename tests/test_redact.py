"""Provider failures that echo a credential never show it.

Every key here is synthetic. Bodies mimic gateways that echo the request back:
JSON messages, plain-text bodies, query strings and auth headers.
"""

import asyncio
import json

import httpx
import pytest

from freefall.config import Config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.redact import MARK, redact
from freefall.types import Frame

OR_KEY = "sk-or-v1-" + "0a" * 16  # synthetic keys, built at runtime
ODD_KEY = "zz9plural-z-alpha-synthetic-777"  # no known shape: only caught as a configured value
GOOGLE_KEY = "AIza" + "S" * 35


@pytest.fixture
def keys(monkeypatch):
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", ODD_KEY)


@pytest.fixture
def mock(monkeypatch):
    def install(handler):
        c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(_http, "client", lambda base_url="": c)

    return install


def fail_with(provider):
    async def go():
        return [c async for c in provider.stream([Message("user", "hi")], images=(Frame(b"j", 4, 2, 0.0),))]

    with pytest.raises(ProviderError) as e:
        asyncio.run(go())
    return str(e.value)


def test_json_message_echoing_the_key_is_scrubbed(keys, mock):
    body = {"error": {"message": f"Invalid API key: {OR_KEY}", "code": 401}, "user_id": "u_123"}
    mock(lambda r: httpx.Response(401, json=body))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    assert OR_KEY not in msg and "sk-or" not in msg and "u_123" not in msg
    assert "HTTP 401" in msg and "Invalid API key" in msg and MARK in msg


def test_plain_text_body_echoing_headers_and_query_is_scrubbed(keys, mock):
    body = (
        f"502 Bad Gateway\nGET /v1/chat?key={GOOGLE_KEY}&alt=sse\n"
        f"Authorization: Bearer {OR_KEY}\nx-api-key: {ODD_KEY}\n"
    )
    mock(lambda r: httpx.Response(502, content=body.encode(), headers={"content-type": "text/plain"}))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    for secret in (OR_KEY, ODD_KEY, GOOGLE_KEY):
        assert secret not in msg
    assert "HTTP 502" in msg and "502 Bad Gateway" in msg and "alt=sse" in msg
    assert "Bearer [redacted]" in msg and "key=[redacted]" in msg


def test_configured_value_without_a_known_shape_is_scrubbed(keys, mock):
    mock(lambda r: httpx.Response(400, json={"error": {"message": f"bad token {ODD_KEY}", "type": "auth_error"}}))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    assert ODD_KEY not in msg and "bad token" in msg


def test_key_at_the_cut_off_is_not_left_half_visible(keys):
    body = json.dumps({"error": {"message": "x" * 380 + OR_KEY}}).encode()
    text = _http._safe_error_text(body)
    assert len(text) <= 400 and "sk-or" not in text and OR_KEY[:12] not in text


def test_stream_error_event_is_scrubbed(keys, mock):
    events = f"data: {json.dumps({'error': {'message': 'upstream said ' + OR_KEY}})}\n\n"
    mock(lambda r: httpx.Response(200, content=events.encode(), headers={"content-type": "text/event-stream"}))
    msg = fail_with(get_provider("openrouter:x/y", Config()))
    assert OR_KEY not in msg and "upstream said" in msg


def test_error_codes_survive(keys):
    assert (
        _http._safe_error_text(json.dumps({"error": {"message": "quota", "code": "rate_limited"}}).encode())
        == "quota (rate_limited)"
    )
    assert (
        _http._safe_error_text(b'[{"error": {"message": "model not found", "status": "NOT_FOUND"}}]')
        == "model not found (NOT_FOUND)"
    )


def test_redact_shapes_and_custom_key_env(monkeypatch):
    monkeypatch.setenv("MY_CLAUDE", "plain-value-without-shape-42")
    cfg = Config()
    cfg.set_key_env("anthropic", "MY_CLAUDE")  # --key-env anthropic=MY_CLAUDE
    body = {"api_key": "ab" * 6, "note": "plain-value-without-shape-42 " + "sk-ant-api03-" + "a" * 8}
    out = redact(json.dumps(body))
    assert "ab" * 6 not in out and "plain-value-without-shape-42" not in out and "sk-ant" not in out
    assert '"note"' in out
    # ordinary words and short values stay
    assert redact("model not found (404), retry later") == "model not found (404), retry later"
    assert redact("Bearer") == "Bearer"


def test_provider_error_scrubs_its_own_message(keys):
    assert OR_KEY not in str(ProviderError(f"boom {OR_KEY}"))


@pytest.mark.parametrize("scheme", ["ApiKey", "Token", "OAuth", "Digest"])
def test_authorization_other_schemes_scrub_the_token_not_the_scheme(scheme):
    # Compat gateways echo headers back with schemes other than Bearer/Basic.
    # The scrubber must not eat the scheme word and leave the token plain.
    token = "abcdef" + "1234567890" + "secret"  # synthetic, built at runtime
    out = redact(f"upstream said Authorization: {scheme} {token} (401)")
    assert token not in out
    assert f"{scheme} {MARK}" in out


def test_jwt_is_scrubbed():
    # Synthetic three-segment shape, assembled at runtime (like the keys above)
    # so no literal token-shaped string sits in the source for secret scanners.
    jwt = ".".join(
        [
            "eyJ" + "hbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
            "eyJ" + "zdWIiOiJ0ZXN0LXN1YmplY3QifQ",
            "dGVzdHNpZ25hdHVyZWR1bW15",
        ]
    )
    out = redact(f"token rejected: {jwt} retry later")
    assert jwt not in out
    assert "token rejected:" in out and "retry later" in out


def test_longest_extra_secret_wins_over_its_prefix():
    long = "secret" + "1234567890"  # synthetic, built at runtime
    out = redact(f"a {long} b", extra=[long[:9], long])
    assert long not in out
    assert "4567890" not in out
    assert out == f"a {MARK} b"


@pytest.mark.parametrize("scheme", ["CustomScheme", "Foo", "x"])
def test_unknown_authorization_scheme_never_leaves_its_token(scheme):
    # A scheme the scrubber does not know cannot be told apart from the token,
    # so nothing of the value may survive (a long scheme used to be eaten
    # itself, leaving the token plain).
    token = "abcdef" + "1234567890" + "secret"  # synthetic, built at runtime
    out = redact(f"upstream said Authorization: {scheme} {token} (401)")
    assert token not in out
    assert MARK in out


FAKE_PASS = "-".join(["synthetic", "proxy", "pass"])  # built at runtime, not a literal credential


@pytest.mark.parametrize(
    "text, kept",
    [
        (f"InvalidProxy: socks5h://user:ab/{FAKE_PASS}@127.0.0.1:9", "socks5h://[redacted]@127.0.0.1:9"),
        (
            f"cannot connect to http://u:p@ss/{FAKE_PASS}@proxy.example:3128 now",
            "http://[redacted]@proxy.example:3128 now",
        ),
        ("https://api.example/v1/models is fine", "https://api.example/v1/models is fine"),
    ],
)
def test_url_credentials_are_scrubbed_whatever_the_password_holds(text, kept):
    out = redact(text)
    assert kept in out and FAKE_PASS not in out


def test_proxy_passwords_in_use_are_scrubbed_anywhere(monkeypatch):
    # A password from the proxy setting is hidden even outside a URL, raw or
    # percent-decoded; nothing needs to pass it in as extra.
    # Built at runtime from parts, so no literal looks like a credential.
    head, tail = "synthetic", "proxy-pass"
    raw, encoded = f"{head}/{tail}", f"{head}%2F{tail}"
    monkeypatch.setenv("SOCKS_PROXY", "socks5://user:" + encoded + "@127.0.0.1:9")
    out = redact(f"auth failed: {raw} and {encoded}")
    assert tail not in out and out.count(MARK) == 2


@pytest.mark.parametrize("unit", ["http://a/", "://", "a@", "http://u:p@h/"])
def test_redact_stays_fast_on_long_text_without_spaces(unit):
    # A provider can return a huge error body; the URL scrub must stay linear.
    import time

    text = unit * (200_000 // len(unit))
    start = time.perf_counter()
    out = redact(text)
    assert time.perf_counter() - start < 0.2
    assert len(out) <= len(text)


def test_redact_scans_only_the_first_64_kb():
    from freefall.redact import MAX_SCAN

    out = redact("x" * MAX_SCAN + "tail")
    assert len(out) == MAX_SCAN and "tail" not in out


def test_ollama_api_key_is_scrubbed_from_provider_errors(mock, monkeypatch):
    # public #1276, #1283: a gateway that echoes the Ollama key back.
    odd_ollama = "-".join(["zz9ollama", "synthetic", "777"])
    monkeypatch.setenv("OLLAMA_API_KEY", odd_ollama)
    mock(lambda r: httpx.Response(401, json={"error": {"message": f"bad key {odd_ollama}"}}))
    err = fail_with(get_provider("ollama:llava", Config()))
    assert odd_ollama not in err and MARK in err


# A PEM private key block, assembled from parts so no literal in the tree looks
# like a credential (upstream #1384). A Google service-account JSON and an SSH
# key both carry one, and a gateway that echoes the request body puts the whole
# block in an error message that the brain then shows and logs.
PEM_BODY = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj"


def _pem(kind: str = "PRIVATE KEY", close: bool = True) -> str:
    head, tail = "-----BEGIN ", "-----"
    lines = [head + kind + tail, PEM_BODY]
    if close:
        lines.append("-----END " + kind + tail)
    return "\n".join(lines)


@pytest.mark.parametrize(
    "kind",
    [
        "PRIVATE KEY",
        "RSA PRIVATE KEY",
        "EC PRIVATE KEY",
        "OPENSSH PRIVATE KEY",
        "ENCRYPTED PRIVATE KEY",
        "PGP PRIVATE KEY BLOCK",
    ],
)
def test_pem_private_key_block_is_scrubbed(kind):
    out = redact(f"provider rejected the request: {_pem(kind)} (status 401)")
    assert "BEGIN" not in out and PEM_BODY not in out
    assert out == f"provider rejected the request: {MARK} (status 401)"


def test_pem_block_without_its_footer_is_scrubbed_to_the_end():
    # A truncated error body: a half-key is still a key, so fail closed.
    out = redact(f"bad key: {_pem(close=False)}\nMOREBODY")
    assert out == "bad key: " + MARK


def test_pem_block_inside_json_with_escaped_newlines_is_scrubbed():
    block = _pem().replace("\n", "\\n")
    out = redact(json.dumps({"error": "invalid_grant", "key": block}))
    assert PEM_BODY not in out and "invalid_grant" in out


def test_private_key_words_without_a_block_are_left_alone():
    for text in (
        "PRIVATE KEY is not a phrase we use",
        "the private key file is missing",
        "-----BEGIN PUBLIC KEY-----\nMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A\n-----END PUBLIC KEY-----",
    ):
        assert redact(text) == text


def test_short_proxy_password_is_scrubbed_outside_a_url(monkeypatch):
    # upstream #2074, #2115, #2150: the key length floor hid nothing under 8
    # characters, but a proxy password is a known credential.
    short = "abc" + "123"
    monkeypatch.setenv("HTTPS_PROXY", f"http://user:{short}@127.0.0.1:9")
    assert redact(f"proxy auth failed for password {short} retry") == f"proxy auth failed for password {MARK} retry"
    # Only where it stands alone: words that contain it stay readable.
    assert redact(f"x{short}y and {short}4 stay") == f"x{short}y and {short}4 stay"


def test_short_proxy_password_with_punctuation_ends_is_scrubbed(monkeypatch):
    short = "!" + "pw" + "@"
    monkeypatch.setenv("HTTPS_PROXY", "http://user:" + "%21pw%40" + "@127.0.0.1:9")
    out = redact(f"auth failed:{short}retry")
    assert out == f"auth failed:{MARK}retry"


def test_short_extra_values_and_key_envs_keep_the_floor(monkeypatch):
    # Key values under 8 characters are not keys and would scrub ordinary words.
    monkeypatch.setenv("SOME_API_KEY", "retry")
    assert redact("please retry", ("please",)) == "please retry"


@pytest.mark.parametrize(
    "text",
    [
        "password=correcthorsebatterystaple",
        '{"password": "correcthorsebatterystaple"}',
        "?password=correcthorsebatterystaple&user=ana",
        "Account password: correcthorsebatterystaple",
        "DB_PASSWORD=correcthorsebatterystaple",
        '{"client_secret": "correcthorsebatterystaple"}',
        "refresh_token=correcthorsebatterystaple",
        "X-Auth-Token: correcthorsebatterystaple",
        "Private-Token: correcthorsebatterystaple",
        "auth_token=correcthorsebatterystaple",
        '{"secret_key": "correcthorsebatterystaple"}',
        "AWS_SECRET_ACCESS_KEY=correcthorsebatterystaple",
        "AWS_SESSION_TOKEN=correcthorsebatterystaple",
        "Cookie: session=correcthorsebatterystaple; theme=dark",
        "Set-Cookie: sid=correcthorsebatterystaple; HttpOnly",
    ],
)
def test_a_labelled_credential_is_scrubbed_by_its_label(text):
    # upstream #1447: a password made of words is not random-looking, so only
    # its label marks it as a credential.
    out = redact(text)
    assert "correcthorsebatterystaple" not in out and MARK in out


@pytest.mark.parametrize(
    "body",
    [
        '{"refresh_token": "opaque-value", "error": "invalid_grant"}',
        "{'client_secret': 'opaque-value', 'error': 'invalid_grant'}",
        '{"id_token": "opaque-value"}',
        "id_token=opaque-value&error=invalid_grant",
        "?error=invalid_grant&refreshToken=opaque-value",
        "error=invalid_grant&CLIENT-SECRET=opaque-value",
        "access_token=opaque-value&error=invalid_grant",
    ],
)
def test_oauth_error_fields_are_scrubbed(body):
    # upstream #1711: OAuth token endpoints echo opaque tokens and secrets.
    assert redact(body) == body.replace("opaque-value", MARK)


def test_quoted_client_secret_is_scrubbed_whole_and_keeps_adjacent_fields():
    body = json.dumps({"client_secret": 'opaque & "quoted" value', "status": 401})
    assert json.loads(redact(body)) == {"client_secret": MARK, "status": 401}


@pytest.mark.parametrize(
    "text",
    [
        "the password is too short",
        "refresh_token_expires_in=3600&invalid_token=invalid_grant",
        "cookie: none",
    ],
)
def test_credential_labels_alone_leave_the_text_readable(text):
    assert redact(text) == text


def test_a_cookie_header_keeps_the_header_name():
    assert redact("Cookie: session=correcthorsebatterystaple") == f"Cookie: {MARK}"


def test_bearer_and_basic_tokens_with_colons_are_scrubbed_whole():
    # upstream #213: an id:secret gateway token or Basic user:pass.
    short_prefix = "v1" + ":" + "super" + "secret999"
    assert redact(f"Authorization: Bearer {short_prefix} (401)") == f"Authorization: Bearer {MARK} (401)"
    long_prefix = "key12345" + ":" + "tail" + "secret999"
    assert redact(f"Authorization: Bearer {long_prefix}") == f"Authorization: Bearer {MARK}"
    basic_pair = "alice" + ":" + "pass" + "word999"
    assert redact(f"Authorization: Basic {basic_pair}") == f"Authorization: Basic {MARK}"


@pytest.mark.parametrize(
    "benign", ["Basic usage: run", "Bearer 12:30:45", "Bearer 12:30:45Z", "Basic 09:15", "Bearer error: 401"]
)
def test_ordinary_text_after_bearer_and_basic_is_kept(benign):
    assert redact(benign) == benign


def test_single_quoted_python_dict_headers_are_scrubbed():
    # upstream #213: repr() of a dict or httpx headers quotes with "'".
    sec = "abc" + "def" + "1234567890"
    api_hdr = redact(f"{{'x-api-key': '{sec}', 'host': 'api.example.com'}}")
    assert api_hdr == f"{{'x-api-key': '{MARK}', 'host': 'api.example.com'}}"
    tok_hdr = redact(f"{{'Authorization': 'Token {sec}', 'host': 'api.example.com'}}")
    assert tok_hdr == f"{{'Authorization': 'Token {MARK}', 'host': 'api.example.com'}}"
    custom_hdr = redact(f"{{'Authorization': 'CustomScheme {sec}', 'host': 'api.example.com'}}")
    assert sec not in custom_hdr and "'host': 'api.example.com'" in custom_hdr


def test_url_fragment_secrets_are_scrubbed_and_a_hash_ends_a_query_secret():
    sec = "frag" + "token" + "987654"
    assert f"#key={MARK}&state=ok" in redact(f"https://example.com/cb#key={sec}&state=ok")
    assert f"?key={MARK}#section" in redact(f"https://example.com/v1?key={sec}#section")


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_" + "A" * 36,  # GitHub classic PAT
        "github_pat_" + "A" * 22 + "_" + "B" * 59,  # GitHub fine-grained PAT
        "GOCSPX-" + "A" * 28,  # Google OAuth client secret
        "AKIA" + "A" * 16,  # AWS access key id
        "glpat-" + "A" * 20,  # GitLab PAT
        "npm_" + "A" * 36,  # npm token
        "pypi-" + "A" * 50,  # PyPI token
        "dckr_pat_" + "A" * 27,  # Docker Hub token
    ],
)
def test_distinctive_credential_shapes_are_scrubbed(secret):
    # Upstream #261. Synthetic shapes assembled at runtime, so no literal
    # token-shaped string sits in the source for secret scanners.
    out = redact(f"upstream said bad credential {secret} (401)")
    assert secret not in out
    assert "upstream said bad credential" in out and "(401)" in out
    assert MARK in out


def test_ordinary_text_near_credential_prefixes_is_kept():
    text = "npm_install failed; see github_pat docs and the AKIA prefix list"
    assert redact(text) == text
