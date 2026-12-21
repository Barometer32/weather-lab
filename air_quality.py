"""Prepare the current AirNow reporting-area AQI for Hopkins, Minnesota."""
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

SOURCE = "https://files.airnowtech.org/airnow/today/reportingarea.dat"
# AirNow's cityzipcodes.csv assigns Hopkins 55343 to Twin Cities, MN.
AREA = "Twin Cities"
OFFSETS = {"CST": timezone(timedelta(hours=-6)), "CDT": timezone(timedelta(hours=-5))}
MAX_AGE = timedelta(hours=3)


def download(url):
    request = Request(url, headers={"User-Agent": "Weather Lab (https://github.com/Barometer32/weather-lab)"})
    with urlopen(request, timeout=20) as response:
        raw = response.read(8_000_001)
    if len(raw) > 8_000_000:
        raise ValueError("AirNow response exceeded size limit")
    return raw


def observation(raw, now):
    readings = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        # O is the current observation. Y and F include daily maxima and forecasts.
        fields = line.split("|", 14)
        if len(fields) < 14 or fields[5] != "O" or fields[7:9] != [AREA, "MN"]:
            continue
        try:
            local = datetime.strptime(f"{fields[1]} {fields[2]}", "%m/%d/%y %H:%M")
            stamp = local.replace(tzinfo=OFFSETS[fields[3]]).astimezone(timezone.utc)
            aqi = int(fields[12])
        except (KeyError, ValueError):
            continue
        if 0 <= aqi < 1000 and now - MAX_AGE < stamp <= now:
            readings.append((stamp, aqi, fields[11], fields[13]))
    if not readings:
        raise ValueError("No recent Twin Cities AQI from AirNow")
    # Use the highest pollutant index within the latest observation hour.
    stamp, aqi, pollutant, category = max(readings)
    return dict(area=AREA, aqi=aqi, pollutant=pollutant, category=category,
                observedAt=stamp.isoformat(), checkedAt=now.isoformat())


def collect(store, now, fetch=None):
    data = observation((fetch or download)(SOURCE), now)

    def merge(previous):
        if previous and (previous["observedAt"], previous["checkedAt"]) > (data["observedAt"], data["checkedAt"]):
            return previous
        return data

    store.update_json("live/aqi.json", merge)
    return data
