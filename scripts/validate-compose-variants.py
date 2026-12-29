#!/usr/bin/env python3
"""Render and validate supported Omni Compose configurations."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parent.parent


def render(values: dict[str, object]) -> dict[str, object]:
    defaults = yaml.safe_load((ROOT / "roles/omni/defaults/main.yml").read_text())
    defaults.update(values)
    defaults.update({
        "omni_oidc_client_secret": "validation-client-secret-at-least-24-characters",
        "omni_admin_email": "admin@example.test",
        "omni_newt_secret": "validation-newt-secret",
        "omni_pangolin_machine_secret": "validation-machine-secret",
    })
    environment = Environment(
        loader=FileSystemLoader(str(ROOT / "roles/omni/templates")),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    environment.filters["to_json"] = json.dumps
    environment.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(pattern, replacement, value)
    text = environment.get_template("compose.yml.j2").render(**defaults)
    return yaml.safe_load(text)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def load_omni_cli_flags(version: str) -> set[str]:
    """Read the CLI flag definitions from the pinned Omni release schema."""
    require(bool(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version)),
            "Omni CLI schema validation requires a stable version tag")
    url = (
        f"https://raw.githubusercontent.com/siderolabs/omni/{version}/"
        "internal/pkg/config/schema.json"
    )
    try:
        with urlopen(url, timeout=20) as response:
            schema = json.load(response)
    except (URLError, OSError, ValueError) as error:
        raise RuntimeError(f"could not read Omni {version} CLI schema: {error}") from error

    flags: set[str] = set()

    def collect(node: object) -> None:
        if isinstance(node, dict):
            flag = node.get("x-cli-flag")
            if isinstance(flag, str):
                flags.add(f"--{flag}")
            for child in node.values():
                collect(child)
        elif isinstance(node, list):
            for child in node:
                collect(child)

    collect(schema)
    require(bool(flags), f"Omni {version}: no CLI flags found in schema")
    return flags


def validate_variant(
    name: str, values: dict[str, object], cli_flags: set[str] | None = None,
) -> None:
    compose = render(values)
    services = compose.get("services", {})
    is_newt = bool(values.get("omni_newt_enabled"))
    is_pocketid = values.get("omni_oidc_provider") == "pocketid"
    require("omni" in services, f"{name}: Omni service is missing")
    command = services["omni"]["command"]
    flags = [arg.split("=", 1)[0] for arg in command]
    if cli_flags is not None:
        unknown = sorted(set(flags) - cli_flags)
        require(not unknown, f"{name}: unsupported Omni CLI flags: {', '.join(unknown)}")
    require(
        "--siderolink-api-advertised-url" not in flags,
        f"{name}: removed SideroLink API flag is present",
    )
    require(
        flags.count("--machine-api-advertised-url") == 1,
        f"{name}: expected exactly one machine API URL flag",
    )
    defaults = yaml.safe_load((ROOT / "roles/omni/defaults/main.yml").read_text())
    endpoint = values.get("omni_endpoint", defaults["omni_endpoint"])
    require(
        f"--machine-api-advertised-url=https://{endpoint}:8090/" in command,
        f"{name}: incorrect machine API advertised URL",
    )
    require(("dex" in services) != is_pocketid, f"{name}: incorrect Dex service presence")
    if is_newt:
        require("ports" not in services["omni"], f"{name}: Newt Omni must not publish ports")
        if "dex" in services:
            require("ports" not in services["dex"], f"{name}: Newt Dex must not publish ports")
        require("newt" in services, f"{name}: Newt service is missing")
    else:
        require(services["omni"].get("network_mode") == "host", f"{name}: direct Omni must use host networking")
    if values.get("omni_pangolin_subnet_router_enabled"):
        require("pangolin-subnet-router" in services, f"{name}: subnet router is missing")


def run_role_assertions(
    ansible: Path,
    environment: dict[str, str],
    playbook: Path,
    extra_vars: dict[str, object],
    *,
    expect_success: bool,
    case_name: str,
) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump(extra_vars, handle)
        vars_path = Path(handle.name)
    try:
        completed = subprocess.run(
            [
                str(ansible),
                "-i",
                "localhost,",
                "--connection",
                "local",
                "--tags",
                "validate",
                "-e",
                f"@{vars_path}",
                str(playbook),
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    finally:
        vars_path.unlink(missing_ok=True)

    succeeded = completed.returncode == 0
    if expect_success and not succeeded:
        raise RuntimeError(
            f"role assertions unexpectedly failed for {case_name}:\n{completed.stdout}\n{completed.stderr}"
        )
    if not expect_success and succeeded:
        raise RuntimeError(f"role assertions unexpectedly succeeded for invalid case {case_name}")


def validate_newt_http2_assertions(ansible: Path, environment: dict[str, str]) -> int:
    defaults = yaml.safe_load((ROOT / "roles/omni/defaults/main.yml").read_text())
    role_vars = yaml.safe_load((ROOT / "roles/omni/vars/main.yml").read_text())
    compatible = role_vars.get("omni_newt_http2_compatible_revisions", {})
    default_version = str(defaults["omni_newt_version"])
    default_commit = str(defaults["omni_newt_source_commit"])

    require(
        compatible.get("1.20.1") == "745110e75fefd6139ada2895818d9a3529c8e33d",
        "roles/omni/vars/main.yml must preserve the previously supported 1.20.1 Newt HTTP/2 pin",
    )
    require(
        compatible.get(default_version) == default_commit,
        f"roles/omni/vars/main.yml must include default Newt HTTP/2 pin {default_version}",
    )

    base_vars: dict[str, object] = {
        "omni_oidc_provider": "dex",
        "omni_admin_password": "validation-admin-password",
        "omni_oidc_client_secret": "validation-client-secret-at-least-24-characters",
        "omni_advertised_ip": "192.0.2.10",
        "omni_private_ip": "192.0.2.10",
        "omni_newt_enabled": True,
        "omni_newt_pangolin_endpoint": "https://pangolin.example.test",
        "omni_newt_id": "validation-site",
        "omni_newt_secret": "validation-newt-secret",
        "omni_newt_http2_enabled": True,
    }

    with tempfile.TemporaryDirectory(prefix="ansible-omni-assert-") as tempdir:
        playbook = Path(tempdir) / "validate.yml"
        playbook.write_text(
            "---\n"
            "- hosts: localhost\n"
            "  connection: local\n"
            "  gather_facts: false\n"
            "  roles:\n"
            "    - omni\n"
        )

        cases = 0
        for version, commit in compatible.items():
            run_role_assertions(
                ansible,
                environment,
                playbook,
                {
                    **base_vars,
                    "omni_newt_version": str(version),
                    "omni_newt_source_commit": str(commit),
                },
                expect_success=True,
                case_name=f"newt-http2-{version}",
            )
            cases += 1

        run_role_assertions(
            ansible,
            environment,
            playbook,
            {
                **base_vars,
                "omni_newt_version": "1.20.1",
                "omni_newt_source_commit": default_commit,
            },
            expect_success=False,
            case_name="newt-http2-mismatched-commit",
        )
        cases += 1

        run_role_assertions(
            ansible,
            environment,
            playbook,
            {
                **base_vars,
                "omni_newt_version": "0.0.0-unsupported",
                "omni_newt_source_commit": "0000000000000000000000000000000000000000",
            },
            expect_success=False,
            case_name="newt-http2-unsupported-version",
        )
        cases += 1

    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-cli-schema", action="store_true",
        help="check rendered Omni flags against the pinned release schema",
    )
    args = parser.parse_args()
    defaults = yaml.safe_load((ROOT / "roles/omni/defaults/main.yml").read_text())
    cli_flags = load_omni_cli_flags(str(defaults["omni_version"])) if args.check_cli_schema else None
    for path_text in subprocess.check_output(
        ["git", "ls-files", "*.yml", "*.yaml"], cwd=ROOT, text=True
    ).splitlines():
        yaml.safe_load((ROOT / path_text).read_text())

    ansible = Path(sys.executable).with_name("ansible-playbook")
    if not ansible.exists():
        discovered = shutil.which("ansible-playbook")
        ansible = Path(discovered) if discovered else ansible
    if not ansible.exists():
        raise RuntimeError("ansible-playbook is required for syntax validation")
    environment = os.environ.copy()
    environment.setdefault("ANSIBLE_LOCAL_TEMP", "/tmp/ansible-local")
    Path(environment["ANSIBLE_LOCAL_TEMP"]).mkdir(parents=True, exist_ok=True)
    subprocess.run([str(ansible), "--syntax-check", "site.yml"], cwd=ROOT, check=True, env=environment)

    common_newt = {
        "omni_newt_enabled": True,
        "omni_newt_pangolin_endpoint": "https://pangolin.example.test",
        "omni_newt_id": "validation-site",
    }
    variants = {
        "dex-direct": {"omni_oidc_provider": "dex"},
        "dex-newt": {"omni_oidc_provider": "dex", **common_newt},
        "pocketid-direct": {"omni_oidc_provider": "pocketid", "omni_pocketid_url": "https://id.example.test"},
        "pocketid-newt": {"omni_oidc_provider": "pocketid", "omni_pocketid_url": "https://id.example.test", **common_newt},
        "pocketid-newt-http2": {
            "omni_oidc_provider": "pocketid", "omni_pocketid_url": "https://id.example.test",
            "omni_newt_http2_enabled": True, **common_newt,
        },
        "pocketid-newt-router": {
            "omni_oidc_provider": "pocketid", "omni_pocketid_url": "https://id.example.test",
            "omni_pangolin_subnet_router_enabled": True,
            "omni_pangolin_machine_endpoint": "https://pangolin.example.test",
            "omni_pangolin_machine_id": "validation-machine", **common_newt,
        },
        "dex-external-etcd": {
            "omni_oidc_provider": "dex", "omni_embedded_etcd": False,
            "omni_etcd_endpoints": ["https://etcd.example.test:2379"],
        },
    }
    for name, values in variants.items():
        validate_variant(name, values, cli_flags)
    assertion_cases = validate_newt_http2_assertions(ansible, environment)
    print(f"validated {len(variants)} Compose variants and {assertion_cases} role assertion cases")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, subprocess.CalledProcessError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
