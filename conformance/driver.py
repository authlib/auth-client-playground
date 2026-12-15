"""Run the OpenID Foundation RP test plans against the playground.

The suite plays the provider. This script plays the user and the browser: for
each test module, it sets the provider and the client in the playground,
signs in, and does what the module expects. Then it compares the results with
the expected files of the plan.

The environment chooses the suite and the playground: CONFORMANCE_SERVER,
CONFORMANCE_TOKEN, CONFORMANCE_TARGET and CONFORMANCE_ALIAS.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).parent
SUITE = os.environ.get("CONFORMANCE_SERVER", "https://localhost.emobix.co.uk:8443/")
SUITE = SUITE.rstrip("/") + "/"
TOKEN = os.environ.get("CONFORMANCE_TOKEN")
PLAYGROUND = os.environ.get("CONFORMANCE_TARGET", "http://playground:4000").rstrip("/")
ALIAS = os.environ.get("CONFORMANCE_ALIAS", "auth-client-playground")
PASSED = {"PASSED", "REVIEW"}
OVER = ("FINISHED", "INTERRUPTED")

STATIC_CLIENT = {
    "client_id": "conformance",
    # A public test value. Never use it outside this bench.
    "client_secret": "conformance-secret-0123456789abcdef0123456789abcdef",
    "redirect_uri": f"{PLAYGROUND}/authorize_callback",
}
STATIC = {"client_registration": "static_client", "request_type": "plain_http_request"}
DEFAULTS = {"client_auth_type": "client_secret_basic", "response_mode": "default"}

# Each plan has a suite plan name, its variant, the way the playground gets
# its client, and the steps after the first sign-in.
PLANS = {
    "config": {
        "plan": "oidcc-client-config-certification-test-plan",
        "variant": {**STATIC, **DEFAULTS},
        "client": "static",
        # The key rotation modules need a second sign-in.
        "steps": ["userinfo", "login", "userinfo"],
    },
    "basic": {
        "plan": "oidcc-client-basic-certification-test-plan",
        "variant": STATIC,
        "client": "static",
        "steps": ["userinfo"],
    },
    "basic-dynamic": {
        "plan": "oidcc-client-basic-certification-test-plan",
        "variant": {**STATIC, "client_registration": "dynamic_client"},
        "client": "dynamic",
        "auth_method": "client_secret_basic",
        "steps": ["userinfo"],
    },
    "formpost-basic": {
        "plan": "oidcc-client-formpost-basic-certification-test-plan",
        "variant": STATIC,
        "client": "static",
        "steps": ["userinfo"],
    },
    "dynamic": {
        "plan": "oidcc-client-dynamic-certification-test-plan",
        "variant": DEFAULTS,
        "client": "dynamic",
        "auth_method": "client_secret_basic",
        "steps": ["userinfo", "login", "userinfo"],
    },
    "refresh-token": {
        "plan": "oidcc-client-refreshtoken-test-plan",
        "variant": {**STATIC, **DEFAULTS, "response_type": "code"},
        "client": "static",
        "steps": ["userinfo", "refresh", "userinfo"],
    },
}


class Suite:
    """The API of the conformance suite."""

    def __init__(self):
        self.http = requests.Session()
        if TOKEN:
            self.http.headers["Authorization"] = f"Bearer {TOKEN}"

    def call(self, method, path, **kwargs):
        response = self.http.request(method, SUITE + path, timeout=30, **kwargs)
        response.raise_for_status()
        return response

    def create_plan(self, name, variant, config):
        params = {"planName": name, "variant": json.dumps(variant)}
        return self.call("POST", "api/plan", params=params, json=config).json()

    def plan(self, plan_id):
        return self.call("GET", f"api/plan/{plan_id}").json()

    def create_test(self, plan_id, module, variant):
        params = {"test": module, "plan": plan_id}
        if variant:
            params["variant"] = json.dumps(variant)
        return self.call("POST", "api/runner", params=params).json()["id"]

    def wait(self, test_id, statuses, timeout):
        deadline = time.monotonic() + timeout
        while True:
            info = self.info(test_id)
            if info.get("status") in statuses or time.monotonic() > deadline:
                return info
            time.sleep(1)

    def info(self, test_id):
        return self.call("GET", f"api/info/{test_id}").json()

    def issuer(self, test_id):
        return self.call("GET", f"api/runner/{test_id}").json()["exposed"]["issuer"]

    def stop(self, test_id):
        self.call("DELETE", f"api/runner/{test_id}")

    def export(self, plan_id, path):
        path.write_bytes(self.call("GET", f"api/plan/exporthtml/{plan_id}").content)


def form_data(form):
    """Return the values a browser would submit with ``form``."""
    data = []
    for field in form.find_all(["input", "select", "textarea"]):
        name = field.get("name")
        if not name or field.has_attr("disabled"):
            continue
        if field.name == "select":
            options = field.find_all("option")
            chosen = [option for option in options if option.has_attr("selected")]
            if not chosen and options and not field.has_attr("multiple"):
                chosen = options[:1]
            data += [(name, option.get("value", option.text)) for option in chosen]
            continue
        if field.name == "textarea":
            # Like a browser, drop the newline that follows the opening tag.
            data.append((name, field.text.removeprefix("\n")))
            continue
        kind = (field.get("type") or "text").lower()
        if kind in ("submit", "button", "image", "reset", "file"):
            continue
        if kind in ("checkbox", "radio") and not field.has_attr("checked"):
            continue
        data.append((name, field.get("value", "on" if kind == "checkbox" else "")))
    return data


def auto_submitted_form(page):
    """Return the form a page submits on load, if any.

    The suite posts the form_post responses from an ``onload`` handler, and
    the playground relays them with ``form-post-relay.js``.
    """
    soup = BeautifulSoup(page.text, "html.parser")
    form = soup.find("form", id="form-post-relay")
    if form is None and "submit()" in page.text:
        form = soup.find("form", method=re.compile("post", re.IGNORECASE))
    if form is None:
        return None
    return urljoin(page.url, form.get("action") or page.url), form_data(form)


def flashes(page):
    """Return the messages the playground shows on ``page``."""
    soup = BeautifulSoup(page.text, "html.parser")
    return [
        " ".join(element.get_text(" ").split())
        for element in soup.select("article[data-type], header[role=alert]")
    ]


def rejected(page):
    """Tell whether the playground shows an error on ``page``."""
    soup = BeautifulSoup(page.text, "html.parser")
    return bool(soup.select("article[data-type=error], header[role=alert]"))


class Browser:
    """A user agent that follows redirections and submits the forms posted by scripts."""

    def __init__(self):
        self.http = requests.Session()
        self.trail = []

    def request(self, method, url, data=None):
        response = self.http.request(
            method, url, data=data, allow_redirects=False, timeout=30
        )
        self.trail.append(f"{method} {short(url)} {response.status_code}")
        return self.follow(response)

    def follow(self, response):
        """Follow the redirections and the forms posted by scripts, like a browser."""
        for _ in range(20):
            if response.is_redirect:
                url = urljoin(response.url, response.headers["Location"])
                response = self.http.get(url, allow_redirects=False, timeout=30)
                self.trail.append(f"GET {short(url)} {response.status_code}")
                continue
            if submitted := auto_submitted_form(response):
                url, data = submitted
                # A cross-site POST carries no SameSite=Lax cookie.
                same_site = urlparse(url).netloc == urlparse(response.url).netloc
                http = self.http if same_site else requests.Session()
                response = http.post(url, data=data, allow_redirects=False, timeout=30)
                self.trail.append(f"POST {short(url)} {response.status_code}")
                continue
            return response
        raise RuntimeError("Too many redirections")

    def submit(self, path, field, overrides=()):
        """Submit the form of the playground page at ``path`` that has ``field``."""
        page = self.request("GET", f"{PLAYGROUND}/en{path}")
        form = next(
            (
                form
                for form in BeautifulSoup(page.text, "html.parser").find_all("form")
                if form.find(attrs={"name": field})
            ),
            None,
        )
        if form is None:
            raise RuntimeError(f"No form with {field} on {page.url}: {flashes(page)}")
        data = [
            (name, value) for name, value in form_data(form) if name not in overrides
        ]
        data += [(name, value) for name, value in dict(overrides).items()]
        if form.find("button", attrs={"name": field}) or form.find(
            "input", attrs={"name": field, "type": "submit"}
        ):
            data.append((field, ""))
        action = urljoin(page.url, form.get("action") or page.url)
        return self.request("POST", action, data=data)


def short(url):
    """Return ``url`` without its query, to keep the trail readable."""
    parts = urlparse(url)
    return f"{parts.netloc}{parts.path}{'?…' if parts.query else ''}"


def play(browser, plan, issuer, messages, finished):
    """Set the provider and the client in the playground, sign in, and do the steps.

    ``messages`` gets the messages the playground shows after each step. The
    steps stop when the playground shows an error, like a user would, or
    when the module is finished.
    """
    page = browser.submit("/server/discover", "issuer_url", {"issuer_url": issuer})
    messages["provider"] = flashes(page)
    if rejected(page) or finished():
        return
    if plan["client"] == "static":
        page = browser.submit(
            "/client/manual",
            "client_id",
            {
                "client_id": STATIC_CLIENT["client_id"],
                "token_endpoint_auth_method": "client_secret_basic",
                "client_secret": STATIC_CLIENT["client_secret"],
            },
        )
    else:
        page = browser.submit(
            "/client/dynamic", "register", {"auth_method": plan["auth_method"]}
        )
    messages["client"] = flashes(page)
    for index, step in enumerate(["login", *plan["steps"]]):
        if rejected(page) or finished():
            return
        if step == "login":
            page = browser.request("GET", f"{PLAYGROUND}/authorize")
        else:
            page = browser.submit("/tokens", step)
        messages[f"{index}-{step}"] = flashes(page)


def run_module(suite, plan, plan_id, entry, wait):
    """Run one test module and return what happened."""
    module, variant = entry["testModule"], entry.get("variant") or {}
    test_id = suite.create_test(plan_id, module, variant)
    record = {
        "module": module,
        "variant": variant_of(plan, entry),
        "test_id": test_id,
    }
    suite.wait(test_id, {"WAITING", *OVER}, 60)
    browser = Browser()
    record["playground"] = {}

    def finished():
        return suite.info(test_id).get("status") in OVER

    try:
        play(browser, plan, suite.issuer(test_id), record["playground"], finished)
    except (requests.RequestException, RuntimeError, KeyError) as exc:
        record["driver_error"] = f"{type(exc).__name__}: {exc}"
    record["trail"] = browser.trail
    info = suite.wait(test_id, OVER, wait)
    if info.get("status") not in OVER:
        suite.stop(test_id)
        info = suite.wait(test_id, OVER, 15)
    record["result"] = outcome(info)
    return record


def outcome(info):
    """Return the result of a module, or INTERRUPTED when it did not finish."""
    return info.get("result") if info.get("status") == "FINISHED" else "INTERRUPTED"


def matches(expected, record):
    """Tell whether an expected entry is about the module of ``record``."""
    variant = expected.get("variant", {})
    return expected["module"] == record["module"] and all(
        record["variant"].get(key) == value for key, value in variant.items()
    )


def expected_entry(record, expected):
    """Return the index of the expected entry about the module of ``record``, if any."""
    return next(
        (index for index, item in enumerate(expected) if matches(item, record)), None
    )


def wanted_result(record, expected):
    """Return the result expected for the module of ``record``."""
    entry = expected_entry(record, expected)
    return "PASSED" if entry is None else expected[entry]["result"]


def accepted(record, expected):
    """Tell whether the result of ``record`` is the expected one."""
    wanted = wanted_result(record, expected)
    if wanted == "PASSED":
        return record["result"] in PASSED
    return record["result"] == wanted


def compare(records, expected):
    """Return the unexpected results and the expected entries no module used."""
    unexpected = [
        (record, wanted_result(record, expected))
        for record in records
        if not accepted(record, expected)
    ]
    used = {expected_entry(record, expected) for record in records}
    unused = [item for index, item in enumerate(expected) if index not in used]
    return unexpected, unused


def expected_results(name):
    """Return the expected results of the plan called ``name``."""
    path = HERE / "expected-failures" / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else []


def report(records, expected):
    """Print the results that are not the expected ones, and tell if there are none."""
    unexpected, unused = compare(records, expected)
    for record, wanted in unexpected:
        print(
            f"Unexpected result for {record['module']}: {record['result']}, "
            f"expected {wanted}. Template entry:",
            file=sys.stderr,
        )
        template = {
            "module": record["module"],
            "variant": record["variant"],
            "result": record["result"],
            "comment": "",
        }
        print(json.dumps(template, indent=2), file=sys.stderr)
        if record.get("playground"):
            print(f"Playground messages: {record['playground']}", file=sys.stderr)
        if record.get("driver_error"):
            print(f"Driver error: {record['driver_error']}", file=sys.stderr)
    for item in unused:
        print(f"Expected entry that no longer happens: {item}", file=sys.stderr)
    return not unexpected and not unused


def run_modules(suite, name, plan, plan_id, entries, results, wait):
    """Run the modules of ``entries`` in a plan, and return their records."""
    records = []
    with (results / f"{name}.jsonl").open("a") as log:
        for entry in entries:
            record = run_module(suite, plan, plan_id, entry, wait)
            records.append(record)
            log.write(json.dumps(record) + "\n")
            print(f"{module_label(record):70} {record['result']}", flush=True)
    return records


def module_label(record):
    """Return ``name[key=value]...``, as the suite runner shows a module."""
    variant = "".join(f"[{key}={value}]" for key, value in record["variant"].items())
    return f"{record['module']}{variant}"


def run_plan(suite, name, results, wait):
    """Run every module of a new plan, and tell if the results are the expected ones."""
    plan = PLANS[name]
    config = {"alias": f"{ALIAS}-{name}", "description": name}
    if plan["client"] == "static":
        config["client"] = STATIC_CLIENT
    created = suite.create_plan(plan["plan"], plan["variant"], config)
    print(f"== {name}: {SUITE}plan-detail.html?plan={created['id']}", flush=True)
    records = run_modules(
        suite, name, plan, created["id"], created["modules"], results, wait
    )
    suite.export(created["id"], results / f"{name}.zip")
    return report(records, expected_results(name))


def parse_module(text):
    """Split ``name[key=value][key=value]`` into a module name and a variant filter."""
    name, bracket, rest = text.partition("[")
    return name, dict(re.findall(r"\[([^=\]]+)=([^\]]*)\]", bracket + rest))


def last_record(suite, plan, entry):
    """Return the record of the last run of a module of a plan."""
    record = {"module": entry["testModule"], "variant": variant_of(plan, entry)}
    instances = entry.get("instances") or []
    record["result"] = outcome(suite.info(instances[-1])) if instances else None
    return record


def resume_plan(suite, plan_id, modules, results, wait):
    """Run modules again in an existing plan, and tell if the results are the expected ones.

    Without ``modules``, run the modules whose last result is not the expected
    one, or that never ran.
    """
    try:
        created = suite.plan(plan_id)
    except requests.HTTPError as exc:
        if exc.response.status_code != 404:
            raise
        raise SystemExit(f"The suite has no plan {plan_id}.") from exc
    if created.get("immutable"):
        raise SystemExit(f"The plan {plan_id} is published and cannot change.")
    entries = created["modules"]
    name = bench_plan(created, plan_id)
    client = (created.get("config") or {}).get("client") or {}
    if PLANS[name]["client"] == "static" and any(
        client.get(key) != value for key, value in STATIC_CLIENT.items()
    ):
        raise SystemExit(f"The plan {plan_id} does not use the client of the bench.")
    plan = {**PLANS[name], "variant": created.get("variant") or {}}
    print(f"== {name}: {SUITE}plan-detail.html?plan={plan_id}", flush=True)

    records = [last_record(suite, plan, entry) for entry in entries]
    expected = expected_results(name)
    if modules:
        filters = [parse_module(module) for module in modules]
        unknown = [
            module
            for module, (module_name, variant) in zip(modules, filters, strict=True)
            if not any(selected(plan, entry, module_name, variant) for entry in entries)
        ]
        if unknown:
            raise SystemExit(f"No module of the plan {plan_id} matches {unknown}.")
        chosen = [
            index
            for index, entry in enumerate(entries)
            if any(selected(plan, entry, *module_filter) for module_filter in filters)
        ]
    else:
        chosen = [
            index
            for index, record in enumerate(records)
            if not accepted(record, expected)
        ]

    reruns = run_modules(
        suite, name, plan, plan_id, [entries[index] for index in chosen], results, wait
    )
    for index, record in zip(chosen, reruns, strict=True):
        records[index] = record
    suite.export(plan_id, results / f"{name}.zip")
    return report(records, expected)


def bench_plan(created, plan_id):
    """Return the name of the bench plan that a suite plan runs.

    The suite plan must have the plan name of the bench plan. Each of its
    modules must have the values of the bench plan variant.
    """
    entries = created["modules"]
    names = [
        name
        for name, plan in PLANS.items()
        if plan["plan"] == created.get("planName")
        and all(
            selected(created, entry, entry["testModule"], plan["variant"])
            for entry in entries
        )
    ]
    if len(names) != 1:
        raise SystemExit(
            f"The plan {plan_id} matches no plan of the bench, or several: {names}."
        )
    return names[0]


def variant_of(plan, entry):
    """Return the variant of a module: the one of the plan, then its own values."""
    return {**(plan.get("variant") or {}), **(entry.get("variant") or {})}


def selected(plan, entry, name, variant):
    """Tell whether a module of a plan has ``name`` and the values of ``variant``."""
    values = variant_of(plan, entry)
    return entry["testModule"] == name and all(
        values.get(key) == value for key, value in variant.items()
    )


def main():
    parser = argparse.ArgumentParser(description="Run the RP test plans.")
    parser.add_argument(
        "names", nargs="*", help="plans, or with --plan, modules of the plan"
    )
    parser.add_argument("--plan", help="run modules again in this existing plan")
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument(
        "--wait", type=int, default=30, help="seconds to wait for a module to finish"
    )
    args = parser.parse_args()
    suite = Suite()
    args.results.mkdir(exist_ok=True)
    if args.plan:
        return (
            0
            if resume_plan(suite, args.plan, args.names, args.results, args.wait)
            else 1
        )

    unknown = [name for name in args.names if name not in PLANS]
    if unknown or not args.names:
        parser.error(f"choose plans among {', '.join(PLANS)}")
    outcomes = [run_plan(suite, name, args.results, args.wait) for name in args.names]
    return 0 if all(outcomes) else 1


if __name__ == "__main__":
    sys.exit(main())
