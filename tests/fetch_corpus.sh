#!/usr/bin/env bash
# Downloads the public files the real-world tests run against (about 80 MB, needs git and curl).
# Nothing here is redistributed with visio2graph; each repository keeps its own licence.
#   usage: tests/fetch_corpus.sh [target-dir]      (default: tests/corpus)
# then:    python -m pytest tests -q               (corpus tests stop being skipped)
set -u
here="$(cd "$(dirname "$0")" && pwd)"
dir="${1:-$(dirname "$0")/corpus}"
mkdir -p "$dir" && cd "$dir" || exit 1

clone() {   # name  repo  [sparse path]
  [ -d "$1" ] && { echo "have $1"; return; }
  if [ -n "${3:-}" ]; then
    git clone -q --depth 1 --filter=blob:none --sparse "https://github.com/$2" "$1" && (cd "$1" && git sparse-checkout set "$3")
  else
    git clone -q --depth 1 "https://github.com/$2" "$1"
  fi
  echo "fetched $1"
}

# genuine Visio-authored files (.vsdx/.vsdm/.vsd), including damaged ones
clone dave-howard_vsdx      dave-howard/vsdx
clone LibreOffice_libvisio  LibreOffice/libvisio
clone apache_poi            apache/poi            test-data/diagram
# a hand-drawn campus network diagram made in Visio
clone pondzod               pondzod/homework      file_temp
# network diagrams in draw.io format: generated from CDP/LLDP data, and hand-made templates
clone netasservice_nettopo  netasservice/nettopo
clone gwoodwa1_netdiag      gwoodwa1/netdiag
clone jgraph_drawio         jgraph/drawio         src/main/webapp/templates/network

# genuine network drawings (Azure reference architectures, lab topologies, office / WAN / homelab networks), file by file
list="$here/real_network.tsv"
got=0; bad=0
while IFS=$'\t' read -r path sum url _; do
  case "$path" in ''|'#'*) continue;; esac
  f="real_network/$path"
  if [ ! -s "$f" ]; then
    mkdir -p "$(dirname "$f")"
    curl -fsSL --retry 2 --max-time 120 -o "$f.part" "$url" && mv "$f.part" "$f" || { rm -f "$f.part"; echo "failed: $url"; bad=$((bad+1)); continue; }
  fi
  [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$sum" ] || echo "note: $path has changed at its source; tests that check its exact content are skipped"
  got=$((got+1))
done < "$list"
echo "real_network: $got files, $bad failed"
