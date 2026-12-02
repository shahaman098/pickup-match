"""Serve the Pickup Match coordinator interface on loopback."""

import argparse
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs

from pickup_match import match_offers, read_plan_inputs


ROOT = Path(__file__).resolve().parent
MAX_INPUT_BYTES = 1024 * 1024
FILES = {
    "/": ("web/index.html", "text/html"),
    "/styles.css": ("web/styles.css", "text/css"),
    "/app.js": ("web/app.js", "text/javascript"),
    "/samples/contention.json": ("competition-demo.json", "application/json"),
    "/samples/review.json": ("demo.json", "application/json"),
    "/samples/multi-site.json": ("multi-site-demo.json", "application/json"),
}


class PickupHandler(BaseHTTPRequestHandler):
    def origin(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def send_content(self, status, content_type, content):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, status, value):
        self.send_content(status, "application/json", json.dumps(value).encode("utf-8"))

    def do_GET(self):
        entry = FILES.get(self.path)
        if entry is None:
            self.send_json(404, {"error": "Page not found."})
            return
        filename, content_type = entry
        self.send_content(200, content_type, (ROOT / filename).read_bytes())

    def do_POST(self):
        path, _, query = self.path.partition("?")
        if path != "/plan":
            self.send_json(404, {"error": "Page not found."})
            return
        if self.headers.get("Origin", self.origin()) != self.origin():
            self.send_json(403, {"error": "Use the local Pickup Match page to build a plan."})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Upload an offers and sites JSON file."})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length < 1:
                raise ValueError("The input file is empty.")
            if length > MAX_INPUT_BYTES:
                self.send_json(413, {"error": "Use a JSON file smaller than 1 MiB."})
                return
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            offers, sites = read_plan_inputs(data)
            closed_site_id = parse_qs(query).get("closed_site", [""])[0]
            closed_site = None
            if closed_site_id:
                closed_site = next((site for site in sites if site.id == closed_site_id), None)
                if closed_site is None:
                    raise ValueError("The selected receiving site is not in this input.")
                sites = [site for site in sites if site.id != closed_site_id]
            report = match_offers(offers, sites)
            baseline = match_offers(offers, sites, state_limit=0)
            windows = utc_windows(report)
            baseline_windows = utc_windows(baseline)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
            self.send_json(400, {"error": str(error)})
            return
        result = {
            "plan": report,
            "sites": [{"id": site.id, "capacity": site.capacity} for site in sites],
            "utc_windows": windows,
            "first_fit": {"plan": baseline, "utc_windows": baseline_windows},
        }
        if closed_site is not None:
            result["closed_site"] = {"id": closed_site.id, "capacity": closed_site.capacity}
        self.send_json(200, result)


def utc_windows(plan):
    return {
        row["offer_id"]: [
            datetime.fromisoformat(row[key]).astimezone(UTC).isoformat()
            for key in ("collection_start", "collection_end")
        ]
        for row in plan["matches"]
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5191)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), PickupHandler) as server:
        print(f"Pickup Match is available at http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
