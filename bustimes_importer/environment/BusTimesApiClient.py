import requests

class BusTimesApiClient:
    def __init__(self, base_uri: str = "https://bustimes.org/api/"):
        self._base_uri = base_uri

    def get_json(self, path_or_url: str) -> dict:
        url = path_or_url if path_or_url.startswith("http") else self._base_uri + path_or_url
        response = requests.get(url)
        response.raise_for_status()
        return response.json()
