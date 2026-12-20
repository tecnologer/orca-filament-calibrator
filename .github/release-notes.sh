#!/bin/sh
# Imprime la sección de CHANGELOG.md para la versión de la cabecera del plugin ("## 0.2.0",
# "## v0.2.0" o "## [0.2.0] - fecha"), sin líneas en blanco al inicio ni al final.
# Sale con 1 si esa versión no tiene sección o está vacía. Lo usan test.yml y release.yml.
version=$(sed -n 's/^# version = "\(.*\)"$/\1/p' filament_calibrator_any.py)
notes=$(awk -v v="$version" '
  /^## / { if (found) exit; h = $2; gsub(/[][v]/, "", h); found = (h == v); next }
  found' CHANGELOG.md | awk 'NF { while (n-- > 0) print ""; n = 0; print; seen = 1; next } seen { n++ }')
if [ -z "$notes" ]; then
  echo "CHANGELOG.md has no section for $version" >&2
  exit 1
fi
printf '%s\n' "$notes"
