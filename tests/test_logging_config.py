import logging

import httpx
import pytest

from errors import MetadataUnavailableError
from logging_config import configure_logging
from title_resolver import TitleResolver


@pytest.mark.parametrize("status_code", [200, 401])
def test_tmdb_api_key_is_not_logged(
    caplog: pytest.LogCaptureFixture,
    status_code: int,
) -> None:
    fake_key = "test-secret-do-not-log"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["api_key"] == fake_key
        return httpx.Response(status_code, json={"results": []})

    resolver = TitleResolver(
        api_key=fake_key,
        transport=httpx.MockTransport(handler),
    )

    with (
        caplog.at_level(logging.INFO),
        caplog.at_level(logging.INFO, logger="httpx"),
        caplog.at_level(logging.DEBUG, logger="httpcore"),
    ):
        configure_logging()

        if status_code == 200:
            assert resolver.lookup_metadata("Example Movie") is None
        else:
            with pytest.raises(MetadataUnavailableError) as error:
                resolver.lookup_metadata("Example Movie")

            assert fake_key not in str(error.value)

        logging.getLogger("kino_agent").info("Search completed")

    assert fake_key not in caplog.text
    assert "api_key=" not in caplog.text
    assert "Search completed" in caplog.text
