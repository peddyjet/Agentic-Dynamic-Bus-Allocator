import hashlib
import json
import zipfile
import threading
from bustimes_importer.environment.BusTimesApiClient import BusTimesApiClient

class CacheWritingClient(BusTimesApiClient):
    def __init__(self, inner: BusTimesApiClient):
        super().__init__(inner._base_uri)
        self._inner = inner
        self._captured: dict[str, dict] = {}
        self._lock = threading.Lock()

    def get_json(self, path_or_url: str) -> dict:
        result = self._inner.get_json(path_or_url)
        with self._lock:
            self._captured[path_or_url] = result
        return result

    def save_to(self, zip_path: str) -> None:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for key, value in self._captured.items():
                entry_name = hashlib.sha256(key.encode()).hexdigest() + ".json"
                archive.writestr(entry_name, json.dumps({"key": key, "value": value}))
