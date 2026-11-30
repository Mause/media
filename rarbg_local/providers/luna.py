import logging
from asyncio import as_completed
from collections.abc import AsyncGenerator, Callable, Generator
from datetime import datetime, timezone
from os.path import exists
from typing import Annotated, Literal, cast

import aiohttp
from aiocache.base import BaseCache
from fastapi import Request
from healthcheck import HealthcheckCallbackResponse, HealthcheckStatus
from pydantic import (
    AnyUrl,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NaiveDatetime,
    PlainSerializer,
    TypeAdapter,
)
from pydantic.types import AwareDatetime
from pydantic_xml import BaseXmlModel, element, wrapped

from ..cache import get_cache
from ..singleton import get, request_var
from .abc import ImdbId, ITorrent, MovieProvider, ProviderSource, TmdbId

logger = logging.getLogger(__name__)
fmt = "%Y%m%dT%H%M%S"
url = "https://luna-scraper.mel.pipelabs.cloud/"
LUNA_SCHEDULE = 'luna-schedule'


def mk(prefix: str) -> Callable[[str], str]:
    def to_title(s: str) -> str:
        return prefix + s.title()

    return to_title


class Base(BaseXmlModel):
    model_config = ConfigDict(
        alias_generator=mk(''),
        validate_by_name=False,
        validate_by_alias=True,
        extra='forbid',
    )


WeirdDateTime = Annotated[
    AwareDatetime,
    BeforeValidator(lambda x: datetime.strptime(x, fmt).astimezone(tz=timezone.utc)),
    PlainSerializer(lambda x: x.strftime(fmt)),
]


class Movie(Base):
    model_config = ConfigDict(
        alias_generator=mk("Movie_"),
    )
    index: int = element()
    rating_code: str = element()
    name: str = element()
    abbreviation: str = element()
    code: str = element()
    distributor_code: str = element()
    length: int | None = element(nillable=True, default=None)
    synopsis: str | None = element(nillable=True, default=None)
    release_date: NaiveDatetime | None = element(nillable=True, default=None)
    memo_title: str = element()
    reference_number: int = element()
    number_of_prints: int | None = element(nillable=True, default=None)
    genre: str | None = element(nillable=True, default=None)
    print_type: str | None = element(nillable=True, default=None)
    festival_code: str | None = element(nillable=True, default=None)
    numero_code: str | None = element(nillable=True, default=None)
    on_sale_date_time: NaiveDatetime | None = element(nillable=True, default=None)
    imdb_id: Literal['null'] | ImdbId | None = element(
        'Movie_IMDB_ID', nillable=True, default=None
    )
    tmdb_id: TmdbId | None = element('Movie_TMDb_ID', nillable=True, default=None)
    suppress_results: int | None = element(nillable=True, default=None)
    url: AnyUrl = element('Movie_URL')


class Session(Base):
    model_config = ConfigDict(
        alias_generator=mk("Session_"),
    )
    index: int = element()
    movie_code: str = element(tag='Movie_Code')
    url: Annotated[str, Field(alias='Session_URL')]
    date_time: WeirdDateTime
    end_time: WeirdDateTime


class Schedule(Base):
    sessions: list[Session]
    movies: list[Movie]


type HttpRequestStr = str


class ScrapeEndpoints(BaseModel):
    status: HttpRequestStr
    refresh: HttpRequestStr
    feeds: list[HttpRequestStr]


class ScrapeBase(BaseModel):
    error: Literal['Not found']
    endpoints: ScrapeEndpoints


class Header(BaseXmlModel):
    model_config = ConfigDict(
        alias_generator=mk("Header_"),
    )


class Rating(BaseXmlModel):
    model_config = ConfigDict(
        alias_generator=mk("Rating_"),
    )
    index: int = element()
    name: str = element()
    code: str = element()


class Ratings(BaseXmlModel):
    model_config = ConfigDict(
        alias_generator=mk("Ratings_"),
    )
    ratings: list[Rating]


class VenueWebData(BaseXmlModel):
    header: Header = element(tag='Header')
    ratings: list[Rating] = wrapped(
        'Ratings',
        element(tag='Rating', default_factory=list),
    )
    movies: list[Movie] = wrapped(
        'MovieList',
        element(tag='Movie', default_factory=list),
    )
    sessions: list[Session] = wrapped(
        'SessionList',
        element(tag='Session', default_factory=list),
    )


async def get_feed(session: aiohttp.ClientSession, endpoint: str) -> VenueWebData:
    method, url = endpoint.split(' ', 1)
    async with session.request(method, url) as response:
        response.raise_for_status()
        xml = await response.content.read()
        return VenueWebData.from_xml(xml)


async def get_raw() -> AsyncGenerator[VenueWebData]:
    async with (
        aiohttp.ClientSession(base_url=url) as session,
        session.get('') as response,
    ):
        res_endpoints = ScrapeBase.model_validate(await response.json())
        for res in as_completed(
            get_feed(session, endpoint) for endpoint in res_endpoints.endpoints.feeds
        ):
            try:
                yield await res
            except Exception as e:
                logger.exception("Error fetching feed: %s", e)


async def get_venue_schedule() -> Schedule:
    request = request_var.get()
    assert isinstance(request, Request)

    cache = cast(BaseCache, await get(request.app, get_cache, request))
    assert isinstance(cache, BaseCache), cache

    luna = await cache.get(LUNA_SCHEDULE)
    if luna:
        return Schedule.model_validate(luna)

    luna = [a async for a in get_raw()]
    await cache.set(LUNA_SCHEDULE, luna, ttl=360)
    return Schedule.model_validate(luna)


class LunaProvider(MovieProvider):
    type = ProviderSource.LUNA

    async def search_for_movie(
        self, imdb_id: ImdbId, tmdb_id: TmdbId
    ) -> AsyncGenerator[ITorrent, None]:
        schedule = await get_venue_schedule()
        for item in self.process(schedule, imdb_id, tmdb_id):
            yield item

    def process(
        self, schedule: Schedule, imdb_id: ImdbId, tmdb_id: TmdbId
    ) -> Generator[ITorrent, None, None]:
        movie = next(
            (
                m
                for m in schedule.movies
                if m.imdb_id == imdb_id or m.tmdb_id == tmdb_id
            ),
            None,
        )
        if not movie:
            return
        for session in schedule.sessions:
            if session.movie_code != movie.code:
                continue
            yield ITorrent(
                title=f"{movie.name} - Session {session.index}",
                source=ProviderSource.LUNA,
                seeders=1,
                download=session.url,
                category="Movie",
            )

    async def health(self) -> HealthcheckCallbackResponse:
        request = request_var.get()
        assert isinstance(request, Request)
        cache = cast(BaseCache, await get(request.app, get_cache, request))
        return HealthcheckCallbackResponse(
            HealthcheckStatus.PASS,
            {  # type: ignore[arg-type]
                'cache_present': await cache.exists(LUNA_SCHEDULE)
            },  # ty: ignore[invalid-argument-type]
        )


async def main() -> None:
    filename = 'luna_venue_schedule.json'

    if exists(filename):
        with open(filename) as f:
            schedule = Schedule.model_validate_json(f.read())
            prov = LunaProvider()
            for torrent in prov.process(
                schedule, imdb_id=ImdbId('tt31176520'), tmdb_id=TmdbId(648878)
            ):
                logger.info('Luna: %s', torrent)

    else:
        raw_schedule = [a async for a in get_raw()]

        with open(filename, 'wb') as f:
            f.write(TypeAdapter(list[VenueWebData]).dump_json(raw_schedule, indent=2))


if __name__ == "__main__":
    import uvloop

    uvloop.run(main())
