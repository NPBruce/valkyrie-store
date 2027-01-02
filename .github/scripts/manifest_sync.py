import sys
import os
import configparser
import requests
from urllib.parse import urlparse
from datetime import datetime, UTC
import logging
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

def get_manifest_path(game_type):
    logging.info(f"Getting manifest path for GameType: {game_type}")
    if game_type == "D2E":
        return "D2E/manifestDownload.ini"
    else:
        return "MoM/manifestDownload.ini"

def get_contentpackmanifest_path(game_type):
    logging.info(f"Getting content pack manifest path for GameType: {game_type}")
    if game_type == "D2E":
        return "D2E/contentPacksManifestDownload.ini"
    else:
        return "MoM/contentPacksManifestDownload.ini"

SUPPORTED_METADATA_EXTENSIONS = (".ini", ".properties")

def fetch_scenario_ini(url, scenario_name=None, retries=3, delay=2, return_filename=False):
    """
    Fetch the scenario metadata file (.ini or .properties) matching scenario_name
    from the given external repository URL.
    For GitHub raw URLs, lists files in the repo and prefers .ini over .properties.
    For non-GitHub URLs, tries to fetch {url}/{scenario_name}.ini then .properties directly.
    When return_filename is True, returns (content, filename) or (None, None).
    """
    def _result(content, filename=None):
        if return_filename:
            return content, filename
        return content

    if url.endswith('/'):
        url = url[:-1]

    parsed = urlparse(url)
    if "raw.githubusercontent.com" in parsed.netloc:
        parts = parsed.path.strip('/').split('/')
        logging.debug(f"Parsed URL parts: {parts}")
        if len(parts) >= 3:
            user, repo, branch = parts[:3]
            repo_path = '/'.join(parts[3:]) if len(parts) > 3 else ''
            if repo_path:
                api_url = f"https://api.github.com/repos/{user}/{repo}/contents/{repo_path}?ref={branch}"
            else:
                api_url = f"https://api.github.com/repos/{user}/{repo}/contents?ref={branch}"
            headers = {}
            token = os.environ.get("GITHUB_TOKEN")
            if token:
                headers["Authorization"] = f"token {token}"
            for attempt in range(1, retries + 1):
                try:
                    resp = requests.get(api_url, headers=headers, timeout=20)
                    if resp.status_code == 200:
                        files = resp.json()
                        if not isinstance(files, list):
                            logging.warning(f"API response is not a list at {api_url}: {files}")
                            return _result(None)
                        metadata_file = None
                        metadata_filename = None
                        if scenario_name:
                            files_by_name = {
                                file["name"].lower(): file
                                for file in files
                                if file.get("name") and file.get("download_url")
                            }
                            for ext in SUPPORTED_METADATA_EXTENSIONS:
                                candidate = f"{scenario_name.lower()}{ext}"
                                if candidate in files_by_name:
                                    matched = files_by_name[candidate]
                                    metadata_file = matched["download_url"]
                                    metadata_filename = matched["name"]
                                    break
                        if metadata_file:
                            file_resp = requests.get(metadata_file, timeout=20)
                            if file_resp.status_code == 200:
                                logging.info(f"Successfully fetched metadata file from: {metadata_file}")
                                return _result(file_resp.text, metadata_filename)
                            else:
                                logging.warning(f"Failed to fetch metadata file from: {metadata_file} (status {file_resp.status_code}), attempt {attempt}/{retries}")
                        else:
                            logging.warning(f"No .ini or .properties file found in repo listing at {api_url}")
                            return _result(None)
                    else:
                        logging.warning(f"Failed to list files from {api_url} (status {resp.status_code}), attempt {attempt}/{retries}")
                except Exception as e:
                    logging.error(f"Exception while listing/fetching metadata file from {api_url} (attempt {attempt}/{retries}): {e}")
                if attempt < retries:
                    time.sleep(delay)
            logging.error(f"All attempts failed to fetch .ini/.properties file from repo at {api_url}")
            return _result(None)
        else:
            logging.warning(f"URL path does not have enough parts to extract user/repo/branch: {url} (parts: {parts})")
    else:
        # Try fetching {url}/{scenario_name}.ini or .properties directly for non-GitHub URLs
        if scenario_name:
            for ext in SUPPORTED_METADATA_EXTENSIONS:
                file_url = f"{url}/{scenario_name}{ext}"
                filename = f"{scenario_name}{ext}"
                for attempt in range(1, retries + 1):
                    try:
                        resp = requests.get(file_url, timeout=20)
                        if resp.status_code == 200:
                            logging.info(f"Successfully fetched metadata file from: {file_url}")
                            return _result(resp.text, filename)
                        elif resp.status_code == 404:
                            logging.info(f"Metadata file not found at: {file_url} (status 404)")
                            break
                        else:
                            logging.warning(f"Failed to fetch metadata file from: {file_url} (status {resp.status_code}), attempt {attempt}/{retries}")
                    except Exception as e:
                        logging.error(f"Exception while fetching metadata file from {file_url} (attempt {attempt}/{retries}): {e}")
                    if attempt < retries:
                        time.sleep(delay)
            logging.error(f"All attempts failed to fetch .ini/.properties file from {url} for {scenario_name}")
        else:
            logging.warning(f"No scenario_name provided for non-GitHub URL: {url}")
    return _result(None)

def fetch_stats():
    """
    Fetch the scenario statistics JSON from Google Drive.
    Returns a dictionary mapping scenario_name (filename, lowercase) to its stats dictionary.
    """
    url = "https://drive.google.com/uc?id=1lEhwFWrryzNH6DUMbte37G1p22SyDhu9&export=download"
    logging.info(f"Fetching stats from: {url}")
    try:
        resp = requests.get(url, timeout=30)
        if resp.status_code == 200:
            data = resp.json()
            stats_map = {}
            if "scenarios_stats" in data:
                for item in data["scenarios_stats"]:
                    # filename is the key - normalize to lowercase
                    if "scenario_name" in item:
                        stats_map[item["scenario_name"].lower()] = item
            logging.info(f"Successfully fetched stats for {len(stats_map)} scenarios.")
            return stats_map
        else:
            logging.warning(f"Failed to fetch stats (status {resp.status_code})")
            return {}
    except Exception as e:
        logging.error(f"Exception while fetching stats: {e}")
        return {}

def get_repo_file_info(url, retries=3, delay=2, file_extension=".valkyrie"):
    """
    Fetches the latest commit date and the actual filename for the main scenario file.
    Returns a dictionary with 'date' and 'filename'.
    """
    logging.info(f"Fetching repo file info for: {url} (extension: {file_extension})")
    parsed = urlparse(url)
    default_result = {"date": "1970-01-01T12:28:29Z", "filename": None}

    if "raw.githubusercontent.com" in parsed.netloc:
        parts = parsed.path.strip('/').split('/')
        if len(parts) >= 3:
            user, repo, branch = parts[:3]
            repo_path = '/'.join(parts[3:]) if len(parts) > 3 else ''
            if repo_path:
                api_url = f"https://api.github.com/repos/{user}/{repo}/contents/{repo_path}?ref={branch}"
            else:
                api_url = f"https://api.github.com/repos/{user}/{repo}/contents?ref={branch}"
            headers = {}
            token = os.environ.get("GITHUB_TOKEN")
            if token:
                headers["Authorization"] = f"token {token}"

            target_file_path = None
            target_filename = None

            for attempt in range(1, retries + 1):
                try:
                    resp = requests.get(api_url, headers=headers, timeout=20)
                    if resp.status_code == 200:
                        files = resp.json()
                        if not isinstance(files, list):
                            logging.warning(f"API response is not a list at {api_url}: {files}")
                            return default_result
                        for file in files:
                            if file["name"].lower().endswith(file_extension.lower()):
                                target_file_path = file["path"]
                                target_filename = file["name"]
                                break
                        if target_file_path:
                            break
                        else:
                            logging.warning(f"No {file_extension} file found in repo listing at {api_url}")
                            return default_result
                    else:
                        logging.warning(f"Failed to list files from {api_url} (status {resp.status_code}), attempt {attempt}/{retries}")
                except Exception as e:
                    logging.error(f"Exception while listing files from {api_url} (attempt {attempt}/{retries}): {e}")
                if attempt < retries:
                    time.sleep(delay)

            if not target_file_path:
                logging.warning(f"No {file_extension} file found after all attempts in {api_url}")
                return default_result

            # Now get the commit date
            repo_api = f"https://api.github.com/repos/{user}/{repo}/commits?sha={branch}&path={target_file_path}"
            for attempt in range(1, retries + 1):
                try:
                    resp = requests.get(repo_api, headers=headers, timeout=20)
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, list) and data:
                            date = data[0]["commit"]["committer"]["date"]
                            logging.info(f"Latest commit date for {target_file_path}: {date}")
                            return {"date": date, "filename": target_filename}
                        else:
                            logging.warning(f"No commits found for {target_file_path} in {url}, attempt {attempt}/{retries}")
                    else:
                        logging.warning(f"Failed to fetch commits from {repo_api} (status {resp.status_code}), attempt {attempt}/{retries}")
                except Exception as e:
                    logging.error(f"Exception while fetching commits from {repo_api} (attempt {attempt}/{retries}): {e}")
                if attempt < retries:
                    time.sleep(delay)

            logging.error(f"All attempts failed to fetch commit date for {target_file_path}")
            return default_result
        else:
            logging.warning(f"Could not parse repo info from url: {url}")
            return default_result
    else:
        logging.info(f"Non-GitHub URL, returning defaults: {url}")
        return default_result

def parse_manifest_ini(manifest_path):
    logging.info(f"Parsing manifest.ini from: {manifest_path}")
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest_content = f.read()
    logging.debug(f"Manifest file content:\n{manifest_content}")
    config = configparser.ConfigParser()
    config.optionxform = str  # preserve case
    config.read_string(manifest_content)
    return config

def write_manifest_download_ini(scenarios, out_path, is_content_pack=False):
    logging.info(f"Writing manifestDownload.ini to: {out_path}")
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            # Write header line with scenario or content pack count
            if is_content_pack:
                f.write(f"# Generated with {len(scenarios)} content packs\n")
            else:
                f.write(f"# Generated with {len(scenarios)} scenarios\n")
            for scenario in scenarios:
                f.write(f'[{scenario["name"]}]\n')
                for k, v in scenario["data"].items():
                    f.write(f"{k}={v}\n")
                f.write("\n")
        if is_content_pack:
            logging.info(f"Finished writing manifestDownload.ini with {len(scenarios)} content packs.")
        else:
            logging.info(f"Finished writing manifestDownload.ini with {len(scenarios)} scenarios.")
    except Exception as e:
        logging.error(f"Failed to write manifestDownload.ini to {out_path}: {e}", exc_info=True)

def process_scenario_section(section, config, stats_map=None, file_extension=".valkyrie"):
    if "external" not in config[section]:
        logging.warning(f"Section [{section}] missing 'external' entry, skipping.")
        return None
    external_url = config[section]["external"]
    scenario_content, metadata_filename = fetch_scenario_ini(
        external_url, scenario_name=section, return_filename=True
    )
    if not scenario_content:
        logging.warning(f"Could not fetch scenario metadata (.ini/.properties) for [{section}], skipping.")
        return None

    is_properties = bool(metadata_filename and metadata_filename.lower().endswith(".properties"))
    comment_prefixes = ('#', ';', '!') if is_properties else ('#', ';')

    # Parse metadata file with interpolation disabled to handle '%' characters
    scenario_config = configparser.ConfigParser(
        interpolation=None,
        comment_prefixes=comment_prefixes
    )
    scenario_config.optionxform = str

    # Try parsing, and if a BOM is present or a section header error occurs, try to recover
    try:
        scenario_config.read_string(scenario_content)
    except configparser.MissingSectionHeaderError as e:
        logging.warning(f"Missing section header or BOM in {metadata_filename} for [{section}]: {e}. Trying to recover.")
        # Remove BOM if present and try again
        cleaned_content = scenario_content.lstrip('\ufeff')
        try:
            scenario_config.read_string(cleaned_content)
        except configparser.MissingSectionHeaderError:
            if not is_properties:
                logging.error(f"Failed to parse {metadata_filename} for [{section}] after BOM removal: {e}")
                return None
            # Support standard sectionless .properties files by wrapping under [Quest]
            try:
                scenario_config.read_string(f"[Quest]\n{cleaned_content}")
            except Exception as e2:
                logging.error(f"Failed to parse .properties file {metadata_filename} for [{section}]: {e2}")
                return None
        except Exception as e2:
            logging.error(f"Failed to parse {metadata_filename} for [{section}] after BOM removal: {e2}")
            return None
    except configparser.InterpolationSyntaxError as e:
        logging.error(f"Interpolation error while parsing {metadata_filename} for [{section}]: {e}")
        return None
    except Exception as e:
        logging.error(f"General error while parsing {metadata_filename} for [{section}]: {e}")
        return None

    # Rename [Quest] to [ScenarioName]
    scenario_data = {}
    if "Quest" in scenario_config:
        for k, v in scenario_config["Quest"].items():
            scenario_data[k] = v
    else:
        # fallback: use first section if not [Quest]
        first_section = scenario_config.sections()[0]
        for k, v in scenario_config[first_section].items():
            scenario_data[k] = v

    # Get repo info (date and filename)
    repo_info = get_repo_file_info(external_url, file_extension=file_extension)

    # Add url and latest_update
    scenario_data["url"] = external_url
    scenario_data["latest_update"] = repo_info["date"]

    # Inject stats if available
    # Try multiple candidates for matching stats:
    # 1. The actual filename found in the repo (if any).
    # 2. The section name + extension (fallback and common pattern).
    candidates = []
    if repo_info["filename"]:
        candidates.append(repo_info["filename"])
    candidates.append(f"{section}{file_extension}")

    found_stats = None
    matched_name = None

    if stats_map:
        for candidate in candidates:
            candidate_lower = candidate.lower()
            if candidate_lower in stats_map:
                found_stats = stats_map[candidate_lower]
                matched_name = candidate
                break

    if found_stats:
        if "scenario_avg_rating" in found_stats:
            scenario_data["rating"] = str(found_stats["scenario_avg_rating"])
        if "scenario_play_count" in found_stats:
            scenario_data["play_count"] = str(found_stats["scenario_play_count"])
        if "scenario_avg_duration" in found_stats:
            scenario_data["duration"] = str(found_stats["scenario_avg_duration"])
        if "scenario_avg_win_ratio" in found_stats:
            scenario_data["win_ratio"] = str(found_stats["scenario_avg_win_ratio"])
        logging.info(f"Injected stats using match: {matched_name}")

    logging.info(f"Parsed scenario: [{section}] with url: {external_url}")

    return {
        "name": section,
        "data": scenario_data
    }

def process_manifest(manifest_path, output_path):
    logging.info(f"---------------------------------")
    logging.info("Manifest path to update: " + output_path)

    # Fetch stats once
    stats_map = fetch_stats()

    config = parse_manifest_ini(manifest_path)
    scenarios = []

    logging.info(f"Found {len(config.sections())} scenarios in manifest.")

    for section in config.sections():
        try:
            scenario = process_scenario_section(section, config, stats_map=stats_map)  # uses default .valkyrie
            if scenario:
                scenarios.append(scenario)
        except Exception as e:
            logging.error(f"Exception while processing section [{section}]: {e}", exc_info=True)

    write_manifest_download_ini(scenarios, output_path, is_content_pack=False)
    logging.info(f"Finished processing manifest: {manifest_path}")

def process_contentpacks_manifest(cp_manifest_path, cp_output_path):
    logging.info(f"---------------------------------")
    logging.info(f"Processing ContentPacks manifest: {cp_manifest_path}")

    # Fetch stats once (or reuse if we wanted to pass it in, but fetching again is safer/easier for now as it's cheap)
    stats_map = fetch_stats()

    cp_config = parse_manifest_ini(cp_manifest_path)
    cp_packs = []

    logging.info(f"Found {len(cp_config.sections())} content packs in ContentPacks manifest.")

    for section in cp_config.sections():
        try:
            contentPack = process_scenario_section(section, cp_config, stats_map=stats_map, file_extension=".valkyrieContentPack")
            if contentPack:
                cp_packs.append(contentPack)
        except Exception as e:
            logging.error(f"Exception while processing ContentPacks section [{section}]: {e}", exc_info=True)

    write_manifest_download_ini(cp_packs, cp_output_path, is_content_pack=True)
    logging.info("ContentPacks manifest_sync finished successfully.")

def main():
    logging.info("Starting manifest_sync.py script")
    if len(sys.argv) < 2:
        logging.error("Usage: manifest_sync.py <GameType>")
        sys.exit(1)
    game_type = sys.argv[1]

    manifest_path = "manifest.ini"
    output_path = get_manifest_path(game_type)
    process_manifest(manifest_path, output_path)

    # --- Repeat for ContentPacks ---
    cp_manifest_path = "contentPacksManifest.ini"
    cp_output_path = get_contentpackmanifest_path(game_type)
    process_contentpacks_manifest(cp_manifest_path, cp_output_path)

if __name__ == "__main__":
    main()