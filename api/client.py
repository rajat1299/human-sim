"""Synchronous SDK. Pass an httpx.Client with a base URL and Bearer authorization."""


class Client:
    def __init__(self, http):
        self.http = http

    def submit(self, raw, key):
        return self.http.post("/experiments", json=raw, headers={
            "Idempotency-Key": key}).raise_for_status().json()

    def run(self, run):
        return self.http.get(f"/runs/{run}").raise_for_status().json()

    def input(self, run):
        return self.http.get(f"/runs/{run}/input").raise_for_status().json()

    def metadata(self, run):
        return self.http.get(f"/runs/{run}/metadata").raise_for_status().json()

    def cancel(self, run):
        return self.http.post(f"/runs/{run}/cancel").raise_for_status().json()

    def events(self, run, after=0):
        return self.http.get(f"/runs/{run}/events", params={"after": after}).raise_for_status().json()

    def outcomes(self, run, **filters):
        offset = 0
        while True:
            page = self.http.get(f"/runs/{run}/outcomes", params={
                **filters, "offset": offset}).raise_for_status().json()
            yield from page["items"]
            offset += len(page["items"])
            if offset >= page["total"]:
                return

    def witness(self, witness):
        return self.http.get(f"/witnesses/{witness}").raise_for_status().json()
