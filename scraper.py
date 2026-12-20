#!/usr/bin/env python3
"""price-scraper: watch product pages, get told when the price drops."""

import argparse
import json
import logging
import math
import sys
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from fetcher import PoliteFetcher, RobotsDenied
from parsers import parse_price
from storage import append_price, history_path, last_price, load_history

log = logging.getLogger("price-scraper")


def load_config(path):
    """Read the config file; fail with a plain-English error, not a traceback.

    A missing sites.json used to die with a bare FileNotFoundError, bad JSON
    with a JSONDecodeError, and a dict without a "sites" key with a KeyError.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise ValueError(
            f"config file {path!r} not found -- copy sites.example.json "
            f"to {path} and fill in real product pages"
        ) from None
    except json.JSONDecodeError as e:
        raise ValueError(f"config file {path!r} is not valid JSON: {e}") from None
    if isinstance(data, dict):
        if "sites" not in data:
            raise ValueError(f"config file {path!r} has no 'sites' key")
        sites = data["sites"]
    else:
        sites = data
    if isinstance(sites, list):
        for site in sites:
            # A hand-edited sites.json can hold alert_below as a string
            # ("99.99") -- validation accepts it, but the check compared
            # float <= str and logged the site as a failure, and the
            # dashboard 500d on the same comparison. Load it as a float
            # here, the one place both the CLI and the web UI read the
            # config through; a value that isn't a number is left alone
            # for validate_sites to reject with a plain error.
            if isinstance(site, dict) and site.get("alert_below") is not None:
                try:
                    site["alert_below"] = float(site["alert_below"])
                except (TypeError, ValueError):
                    pass
    return sites


def validate_sites(sites):
    """Check config entries before the first request goes out.

    A typo in sites.json used to die mid-run with a bare KeyError.
    This fails fast with the site name and the missing key instead.
    Raises ValueError on the first broken entry.
    """
    if not isinstance(sites, list) or not sites:
        raise ValueError("config must hold a non-empty list of sites")
    seen = set()
    history_files = {}
    for i, site in enumerate(sites):
        if not isinstance(site, dict):
            raise ValueError(
                f"site #{i + 1}: expected an object, got {type(site).__name__}"
            )
        name = site.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"site #{i + 1}: missing required 'name'")
        for key in ("url", "price_selector"):
            if not site.get(key):
                raise ValueError(f"site {name!r}: missing required '{key}'")
        # A bare domain ("example.com/w") or a typo'd scheme ("htp://...")
        # used to pass validation and only die at check time, inside the
        # fetcher, with a requests error that never named the bad URL.
        url = site["url"]
        parsed = urlparse(url) if isinstance(url, str) else None
        if parsed is None or parsed.scheme not in ("http", "https") \
                or not parsed.netloc:
            raise ValueError(
                f"site {name!r}: url {url!r} is not a valid http(s) URL -- "
                f"include the scheme, e.g. https://example.com/product"
            )
        if name in seen:
            raise ValueError(f"site {name!r}: duplicate site name")
        seen.add(name)
        # History is one file per product, named by a lossy slug of the
        # name -- "Widget"/"widget" and "AC/DC Widget"/"AC DC Widget"
        # are different names but the same file, so their price
        # histories merged and each product's "previous price" was
        # whatever the other one last recorded.
        history_file = history_path(name).name
        if history_file in history_files:
            raise ValueError(
                f"site {name!r}: would share the history file "
                f"{history_file!r} with {history_files[history_file]!r} -- "
                f"rename one of them"
            )
        history_files[history_file] = name
        threshold = site.get("alert_below")
        if threshold is not None:
            try:
                threshold_value = float(threshold)
            except (TypeError, ValueError):
                raise ValueError(
                    f"site {name!r}: alert_below {threshold!r} is not a number"
                )
            # float() also parses "nan" and "inf" -- a nan threshold
            # never fires (every comparison is False) and an inf one
            # fires on every check, so both silently did the opposite
            # of what the user asked for.
            if not math.isfinite(threshold_value):
                raise ValueError(
                    f"site {name!r}: alert_below {threshold!r} is not a "
                    f"finite number"
                )


def extract_price(html, price_selector, title_selector=None):
    """Pull price (and optional title) out of a page with CSS selectors."""
    soup = BeautifulSoup(html, "html.parser")

    el = soup.select_one(price_selector)
    if el is None:
        raise LookupError(f"price selector {price_selector!r} matched nothing")
    price = parse_price(el.get_text(" ", strip=True))

    title = None
    if title_selector:
        tel = soup.select_one(title_selector)
        if tel is not None:
            title = tel.get_text(" ", strip=True)

    return price, title


def cmd_check(args):
    try:
        sites = load_config(args.config)
        validate_sites(sites)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    fetcher = PoliteFetcher(delay=args.delay, ignore_robots=args.ignore_robots)

    failures = 0
    for site in sites:
        name = site["name"]
        try:
            html = fetcher.get(site["url"])
            price, title = extract_price(
                html, site["price_selector"], site.get("title_selector")
            )
        except RobotsDenied as exc:
            log.warning("%s: skipped -- %s", name, exc)
            continue
        except Exception as exc:  # keep going with the other sites
            log.error("%s: %s: %s", name, type(exc).__name__, exc)
            failures += 1
            continue

        previous = last_price(name)
        append_price(name, price)
        threshold = site.get("alert_below")

        label = f"{name}: ${price:.2f}" + (f"  [{title}]" if title else "")
        if previous is not None and price < previous:
            drop = previous - price
            print(f"PRICE DROP: {label} (was ${previous:.2f}, down ${drop:.2f})")
            log.info("ALERT price drop for %s: %.2f -> %.2f", name, previous, price)
        elif threshold is not None and price <= threshold:
            print(f"BELOW TARGET: {label} (target ${threshold:.2f})")
            log.info("ALERT %s at %.2f, below target %.2f", name, price, threshold)
        else:
            print(label)
            log.info("checked %s: %.2f", name, price)

    return 1 if failures else 0


def cmd_history(args):
    entries = load_history(args.name, args.dir)
    if not entries:
        print(f"no history for {args.name!r}")
        return 0
    for entry in entries:
        print(f"{entry['timestamp']}: ${entry['price']:.2f}")
    return 0


def cmd_add(args):
    """Walk the user through adding a site to the config file."""
    config_path = Path(args.config)
    if config_path.exists():
        try:
            # Same rule as the web form: a broken sites.json is refused
            # up front, with a plain-English error, instead of dying
            # mid-run (bad JSON) or at data["sites"] (no 'sites' key)
            # after the user has answered every prompt.
            sites = load_config(str(config_path))
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not isinstance(sites, list):
            # load_config passes a bare JSON value straight through --
            # a string or number config has no sites to add to.
            print(
                f"error: config file {str(config_path)!r} has no 'sites' list",
                file=sys.stderr,
            )
            return 1
        data = {"sites": sites}
    else:
        data = {"sites": []}

    name = input("Product name: ").strip()
    url = input("Product URL: ").strip()
    price_selector = input("CSS selector for the price element: ").strip()
    title_selector = input("CSS selector for the title (optional): ").strip() or None
    alert_raw = input("Alert when price drops below (optional): ").strip()

    site = {"name": name, "url": url, "price_selector": price_selector}
    if title_selector:
        site["title_selector"] = title_selector
    if alert_raw:
        try:
            site["alert_below"] = float(alert_raw.replace("$", "").replace(",", ""))
        except ValueError:
            print(f"ignoring invalid alert threshold {alert_raw!r}")

    data["sites"].append(site)
    try:
        # The web form validates before saving, but this prompt never did --
        # a typo'd URL or a duplicate name landed in sites.json and only
        # broke the next `check` run. Fail here, before writing anything.
        validate_sites(data["sites"])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    with open(config_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    print(f"added {name!r} to {config_path}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="price-scraper",
        description="Monitor product pages for price drops.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="fetch every configured site once")
    p_check.add_argument("--config", default="sites.json")
    p_check.add_argument(
        "--delay", type=float, default=5.0,
        help="seconds between requests to the same domain",
    )
    p_check.add_argument(
        "--ignore-robots", action="store_true",
        help="skip the robots.txt check (use sparingly)",
    )
    p_check.set_defaults(func=cmd_check)

    p_hist = sub.add_parser("history", help="print the recorded price history")
    p_hist.add_argument("name", help="product name as in the config file")
    p_hist.add_argument("--dir", default="history")
    p_hist.set_defaults(func=cmd_history)

    p_add = sub.add_parser("add", help="interactively add a site to the config")
    p_add.add_argument("--config", default="sites.json")
    p_add.set_defaults(func=cmd_add)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler("price-scraper.log"),
            logging.StreamHandler(sys.stderr),
        ],
    )
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
