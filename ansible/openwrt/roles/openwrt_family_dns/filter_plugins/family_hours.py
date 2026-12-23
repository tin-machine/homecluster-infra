"""Compile daily Japan-time windows for AdGuard Home, dnsdist and nftables."""
import re


def minutes(value):
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("expected a 24-hour HH:MM time")
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def duration(value):
    hours, remainder = divmod(value, 60)
    return f"{hours}h{remainder}m" if remainder else f"{hours}h"


def family_hours(policy, default_hour):
    if not policy:
        return {"windows": [[default_hour * 60, 360]], "resume": f"{default_hour}h",
                "pause": "6h", "suffixes": {}, "patterns": {}}
    windows = []
    overnight = []
    for interval in policy["windows"]:
        start, end = map(minutes, interval.split("-"))
        if start == end:
            raise ValueError("empty daily interval")
        windows.append([start, end])
        if start > end:
            overnight.append((start, end))
    if len(overnight) != 1:
        raise ValueError("include one overnight interval for native service blocking")
    resume, pause = overnight[0]

    # Route only the relevant suffixes to loopback. A partial label wildcard
    # requires routing its parent and testing the full name in dnsdist.
    suffixes = {}
    patterns = {}
    for service, domains in policy["services"].items():
        if not isinstance(domains, list) or not domains:
            raise ValueError("expected a non-empty service domain list")
        routes = set()
        for domain in domains:
            if len(domain) > 253 or not re.fullmatch(r"(?:[a-z0-9*-]{1,63}\.)*[a-z]{2,63}", domain):
                raise ValueError("invalid service domain")
            if "*" in domain:
                label, parent = domain.split(".", 1)
                if "*" in parent or "." not in parent:
                    raise ValueError("expected a wildcard in the leftmost label only")
                patterns.setdefault(parent, []).append(label.replace("-", "%-").replace("*", ".*"))
                domain = parent
            routes.add(domain)
        suffixes[service] = sorted(routes)
    return {"windows": windows, "pause": duration(pause), "resume": duration(resume),
            "suffixes": suffixes, "patterns": patterns}


class FilterModule:
    def filters(self):
        return {"family_hours": family_hours}
