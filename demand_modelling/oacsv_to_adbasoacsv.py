import csv
import datetime
import os

from pyproj import Transformer
from scipy.spatial import KDTree

from bustimes_importer.environment.BusTimesBytesClient import BusTimesBytesClient
from bustimes_importer.environment.EnvironmentFactory import EnvironmentFactory


def oacsv_to_adbasoacsv(adbas_contents: bytes, oacsv_contents: str, output_directory: str,
                        env_config: dict, invert_polarity: bool = False) -> None:
    """
    Create a .adbas-oa.csv file in output_directory from the contents of a .adbas cache and a .oa.csv file.
    env_config is the "environment" section of config.yaml, and must match the operator and date of the cache.

    By default, there is one row per stop, holding its nearest Output Area. With invert_polarity, a .oa-adbas.csv file
    is created instead, with one row per Output Area in the .oa.csv file, holding its nearest stop (never the depot).
    """

    # Convert the .adbas cache into an incomplete Environment object
    factory = EnvironmentFactory(
        env_config["national_operator_code"], datetime.datetime(**env_config["date"]),
        env_config["depot"]["latitude"], env_config["depot"]["longitude"],
        log=True, api_client=BusTimesBytesClient(adbas_contents), include_buses=False)

    # Get the environment and parse the .oa.csv file
    environment = factory.get_environment()
    parsed_oa = [row for row in csv.reader(oacsv_contents.splitlines()) if row]  # Ignore blank lines

    # GPS coordinates (WGS84) to British National Grid; always_xy means longitude comes first
    to_national_grid = Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)

    # We need to split the easting and northing from the parsed_oa into a list of tuples for the KDTree
    oa_coords = [(float(row[2]), float(row[3])) for row in parsed_oa[1:]]  # Skip the header row

    # The OA coordinates are eastings and northings, so the stops must be converted to match
    stops = [stop for stop in environment.stops.values() if not (invert_polarity and stop.is_depot)]
    stop_coords = [to_national_grid.transform(stop.longitude, stop.latitude) for stop in stops]

    rebuilt_oa = [parsed_oa[0].copy() + ["stop_id"]]  # Start with the header row and add a new column for stop_id
    if invert_polarity:
        # Find the closest stop to each Output Area
        _, indexes = KDTree(stop_coords).query(oa_coords)
        for oa_row, index in zip(parsed_oa[1:], indexes):
            rebuilt_oa.append(oa_row + [str(stops[index].id)])
    else:
        # Find the closest Output Area to each stop
        _, indexes = KDTree(oa_coords).query(stop_coords)
        for stop, index in zip(stops, indexes):
            rebuilt_oa.append(parsed_oa[index + 1] + [str(stop.id)])  # +1 to account for the header row

    # Finally, write the rebuilt OA data to a new file in the output_directory
    extension = "oa-adbas.csv" if invert_polarity else "adbas-oa.csv"
    name = env_config["national_operator_code"] + "_" + datetime.date(**env_config["date"]).strftime("%Y%m%d")
    output_file_path = os.path.join(output_directory, f"{name}.{extension}")
    with open(output_file_path, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rebuilt_oa)
    print(f"Saved {output_file_path}")
