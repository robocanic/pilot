#!/usr/bin/env bash

set -Eeuo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
repo_root="$(cd "${script_dir}/.." && pwd)"
frontend_dir="${repo_root}/frontend"
dist_dir="${frontend_dir}/dist"
web_dir="${repo_root}/backend/app/web"
static_dir="${web_dir}/static"

if ! command -v pnpm >/dev/null 2>&1; then
  echo "error: pnpm is required but was not found in PATH" >&2
  exit 1
fi

if [[ ! -f "${frontend_dir}/package.json" ]]; then
  echo "error: frontend/package.json was not found under ${repo_root}" >&2
  exit 1
fi

echo "Building the Pilot frontend..."
pnpm --dir "${frontend_dir}" build

if [[ ! -f "${dist_dir}/index.html" ]]; then
  echo "error: frontend build did not produce ${dist_dir}/index.html" >&2
  exit 1
fi

staging_dir="$(mktemp -d "${web_dir}/.static-build.XXXXXX")"
backup_dir=""

restore_or_clean_up() {
  local exit_code=$?

  trap - EXIT INT TERM

  if [[ -n "${backup_dir}" && -d "${backup_dir}" && ! -e "${static_dir}" ]]; then
    mv "${backup_dir}" "${static_dir}"
  fi
  if [[ -d "${staging_dir}" ]]; then
    rm -rf "${staging_dir}"
  fi

  exit "${exit_code}"
}

trap restore_or_clean_up EXIT INT TERM

cp -R "${dist_dir}/." "${staging_dir}/"

if [[ -e "${static_dir}" ]]; then
  backup_dir="$(mktemp -d "${web_dir}/.static-backup.XXXXXX")"
  rmdir "${backup_dir}"
  mv "${static_dir}" "${backup_dir}"
fi

mv "${staging_dir}" "${static_dir}"

if [[ -n "${backup_dir}" && -d "${backup_dir}" ]]; then
  rm -rf "${backup_dir}"
fi

trap - EXIT INT TERM

echo "Frontend assets copied to ${static_dir}"
