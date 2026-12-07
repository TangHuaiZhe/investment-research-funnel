"""Financial period selection for the post-close scan."""

from datetime import date


def comparable_period(asof):
    month_day = (asof.month, asof.day)
    if month_day < (5, 1):
        return date(asof.year - 1, 9, 30)
    if month_day < (9, 1):
        return date(asof.year, 3, 31)
    if month_day < (11, 1):
        return date(asof.year, 6, 30)
    return date(asof.year, 9, 30)


def prior_period(period):
    return period.replace(year=period.year - 1)


def quarter_start_cumulative(period):
    if period.month == 9:
        return date(period.year, 6, 30)
    if period.month == 6:
        return date(period.year, 3, 31)
    return None
