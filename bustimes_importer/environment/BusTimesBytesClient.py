import io
from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient
from bustimes_importer.environment.BusTimesCachingClient import read_cache

class BusTimesBytesClient(BusTimesApiClient):
    """Serves API responses from the contents of a .adbas cache, without ever calling the API."""

    def __init__(self, adbas_contents: bytes):
        super().__init__()
        self._cache = read_cache(io.BytesIO(adbas_contents))

    def get_json(self, path_or_url: str) -> dict:
        if path_or_url not in self._cache:
            raise ValueError(f"The .adbas cache has no response for '{path_or_url}'. "
                             "Check the operator and date in config.yaml match the cache.")
        return self._cache[path_or_url]
