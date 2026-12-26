import csv
import datetime
import os

from pyproj import Transformer
from scipy.spatial import KDTree

from bustimes_importer.environment.BusTimesBytesClient import BusTimesBytesClient
from bustimes_importer.environment.EnvironmentFactory import EnvironmentFactory


def oacsv_to_adbasoacsv(adbas_contents: bytes, oacsv_contents: str, output_directory: str,
                        env_config: dict) -> None:
    """
    Create a .adbas-oa.csv file in output_directory from the contents of a .adbas cache and a .oa.csv file.
    env_config is the "environment" section of config.yaml, and must match the operator and date of the cache.
    """

    # Convert the .adbas cache into an incomplete Environment object
    factory = EnvironmentFactory(
        env_config["national_operator_code"], datetime.datetime(**env_config["date"]),
        env_config["depot"]["latitude"], env_config["depot"]["longitude"],
        log=True, api_client=BusTimesBytesClient(adbas_contents), include_buses=False)

    # Get the environment and parse the .oa.csv file
    environment = factory.get_environment()
    parsed_oa = [row for row in csv.reader(oacsv_contents.splitlines()) if row]  # Ignore blank lines

    # We need to split the easting and northing from the parsed_oa into a list of tuples for the KDTree
    oa_coords = [(float(row[2]), float(row[3])) for row in parsed_oa[1:]]  # Skip the header row

    # Next, build the KDTree from the oa_coords list
    kd_tree = KDTree(oa_coords)

    # GPS coordinates (WGS84) to British National Grid; always_xy means longitude comes first
    to_national_grid = Transformer.from_crs("EPSG:4326", "EPSG:27700", always_xy=True)

    # Next, iterate through every stop in the environment and find the closest OA stop using the KDTree
    rebuilt_oa = [parsed_oa[0].copy() + ["stop_id"]]  # Start with the header row and add a new column for stop_id
    for stop in environment.stops.values():
        # The OA coordinates are eastings and northings, so the stop must be converted to match
        stop_coord = to_national_grid.transform(stop.longitude, stop.latitude)
        _, index = kd_tree.query(stop_coord)
        closest_oa_stop = parsed_oa[index + 1]  # +1 to account for the header row
        oa_stop_clone = closest_oa_stop.copy()
        oa_stop_clone.append(str(stop.id))  # Append the stop_id to the cloned row
        rebuilt_oa.append(oa_stop_clone)

    # Finally, write the rebuilt OA data to a new .adbas-oa.csv file in the output_directory
    name = env_config["national_operator_code"] + "_" + datetime.date(**env_config["date"]).strftime("%Y%m%d")
    output_file_path = os.path.join(output_directory, f"{name}.adbas-oa.csv")
    with open(output_file_path, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rebuilt_oa)
    print(f"Saved {output_file_path}")
