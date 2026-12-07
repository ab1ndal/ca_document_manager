from datetime import date

from backend import business_days as bd, dashboard_metrics as dm


def test_add_business_days_skips_weekends():
    assert bd.add_business_days(date(2026, 12, 4), 1) == date(2026, 12, 7)   # Fri -> Mon
    assert bd.add_business_days(date(2026, 12, 5), 1) == date(2026, 12, 7)   # Sat -> Mon
    assert bd.add_business_days(date(2026, 12, 1), 21) == date(2026, 12, 30)
    assert bd.add_business_days(date(2026, 12, 1), 0) == date(2026, 12, 1)


def test_business_days_inverse():
    for start in (date(2026, 12, d) for d in range(1, 15)):
        for n in range(0, 30):
            end = bd.add_business_days(start, n)
            assert bd.business_days(start, end) == n or start.weekday() >= 5


def test_dashboard_names_unchanged():
    assert dm.business_days is bd.business_days and dm.add_business_days is bd.add_business_days
