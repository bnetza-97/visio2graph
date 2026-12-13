#!/usr/bin/env bash
# Downloads the public files the real-world tests run against (about 40 MB, needs git).
# Nothing here is redistributed with visio2graph; each repository keeps its own licence.
#   usage: tests/fetch_corpus.sh [target-dir]      (default: tests/corpus)
# then:    python -m pytest tests -q               (corpus tests stop being skipped)
set -u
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
