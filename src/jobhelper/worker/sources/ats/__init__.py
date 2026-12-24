"""Career systems, in the order they are tried. The generic page reader is always last."""

from __future__ import annotations

from jobhelper.worker.sources.ats.base import CareerSiteAdapter
from jobhelper.worker.sources.ats.generic import GenericCareersPage
from jobhelper.worker.sources.ats.public_apis import (
    Ashby,
    Greenhouse,
    Lever,
    Recruitee,
    SmartRecruiters,
    Workable,
)
from jobhelper.worker.sources.ats.unconfirmed import OracleRecruiting, SuccessFactors, Workday
from jobhelper.worker.sources.web import WebFetcher


def all_adapters(web: WebFetcher) -> list[CareerSiteAdapter]:
    return [
        Greenhouse(web),
        Lever(web),
        Ashby(web),
        Recruitee(web),
        Workable(web),
        SmartRecruiters(web),
        Workday(web),
        OracleRecruiting(web),
        SuccessFactors(web),
        GenericCareersPage(web),
    ]
