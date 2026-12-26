import json
import zipfile
import requests
from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient

def read_cache(source) -> dict[str, dict]:
    """Read the API responses from a .adbas cache, given as a path or a binary file object."""
    cache = {}
    with zipfile.ZipFile(source, "r") as archive:
        for name in archive.namelist():
            if not name.endswith(".json"):
                continue
            with archive.open(name) as entry:
                cached = json.load(entry)
                cache[cached["key"]] = cached["value"]
    return cache

class BusTimesCachingClient(BusTimesApiClient):
    def __init__(self, base_uri: str = ""):
        super().__init__(base_uri)
        self._cache: dict[str, dict] = {}

        try:
            self._cache = read_cache(base_uri)
        except (FileNotFoundError, zipfile.BadZipFile):
            pass

    def get_json(self, path_or_url: str) -> dict:
        if path_or_url in self._cache:
            return self._cache[path_or_url]

        url = path_or_url if path_or_url.startswith("http") else self._base_uri + path_or_url
        response = requests.get(url)
        response.raise_for_status()
        return response.json()
