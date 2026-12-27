import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

class BusTimesApiClient:
    def __init__(self, base_uri: str = "https://bustimes.org/api/"):
        self._base_uri = base_uri
        # Wait and try again if the API refuses a request, such as when rate limited
        retry = Retry(total=6, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504), raise_on_status=False)
        self._session = requests.Session()
        self._session.mount("https://", HTTPAdapter(pool_maxsize=12, max_retries=retry))

    def get_json(self, path_or_url: str) -> dict:
        url = path_or_url if path_or_url.startswith("http") else self._base_uri + path_or_url
        response = self._session.get(url, timeout=60)
        response.raise_for_status()
        return response.json()
