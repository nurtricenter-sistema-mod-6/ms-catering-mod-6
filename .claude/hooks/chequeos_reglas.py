"""PostToolUse (Edit|Write): grep determinista de violaciones fáciles de reconocer. Nunca bloquea.

Modo hook: lee el JSON del hook por stdin y revisa solo el archivo editado.
Manual:    uv run --no-project python .claude/hooks/chequeos_reglas.py --todos

Multiplataforma (Windows, macOS, Linux): solo usa la biblioteca estándar.
"""

import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

REGLAS = [
	(
		"D7 reloj inyectable (date.today/datetime.now en la logica)",
		re.compile(r"\b(date\.today|datetime\.(now|utcnow|today))\("),
	),
	(
		"A5 todo exito es 200 (sin 201/204) y no se usa 422",
		re.compile(r"status_code\s*=\s*(201|204|422)\b|HTTP_(201|204|422)_"),
	),
]

# Tests, migraciones, artefactos de build y sobres de eventos quedan fuera.
EXCLUIR = re.compile(
	r"/(tests?|bin|obj|Migrations|migrations|\.venv|node_modules|IntegrationEvents|\.claude|pruebas)/"
	r"|\.(Integration|Unit|Contract)?Tests/|Tests?\.cs$|(^|/)test_[^/]*\.py$|_test\.py$|conftest\.py$"
)
# D7 aplica solo a Domain y Application; Infrastructure es dueña del reloj real.
CAPA_LOGICA = re.compile(r"/[^/]*(domain|application)[^/]*/", re.IGNORECASE)
SOBRE_EVENTO = re.compile(r"/(events|eventos)/|/eventos?\.py$", re.IGNORECASE)
COMENTARIO = re.compile(r"^\s*(//|#|\*|/\*)")
EN_BACKTICKS = re.compile(r"`[^`]*\b(Now|UtcNow|Today|today|now|utcnow|Parse)\b[^`]*`")


def revisar_archivo(ruta: Path) -> list[str]:
	texto_ruta = ruta.as_posix()
	if ruta.suffix != ".py" or EXCLUIR.search(texto_ruta) or not ruta.is_file():
		return []
	hallazgos = []
	lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines()
	for regla, patron in REGLAS:
		if regla.startswith("D7") and (
			not CAPA_LOGICA.search(texto_ruta) or SOBRE_EVENTO.search(texto_ruta)
		):
			continue
		for numero, linea in enumerate(lineas, start=1):
			if not patron.search(linea) or COMENTARIO.search(linea) or EN_BACKTICKS.search(linea):
				continue
			try:
				relativa = ruta.relative_to(RAIZ).as_posix()
			except ValueError:
				relativa = texto_ruta
			hallazgos.append(f"- {relativa}:{numero} [{regla}] {linea.strip()}")
	return hallazgos


def main() -> int:
	if "--todos" in sys.argv[1:]:
		hallazgos = [
			h
			for archivo in sorted(RAIZ.rglob("*.py"))
			if not EXCLUIR.search(archivo.as_posix())
			for h in revisar_archivo(archivo)
		]
		print(f"{len(hallazgos)} hallazgo(s):" if hallazgos else "Sin hallazgos.")
		print("\n".join(hallazgos))
		return 0

	try:
		entrada = json.load(sys.stdin)
		ruta = entrada["tool_input"]["file_path"]
	except (ValueError, KeyError, TypeError):
		return 0
	if not ruta:
		return 0
	hallazgos = revisar_archivo(Path(ruta).resolve())
	if hallazgos:
		contexto = (
			"chequeos-reglas: posibles violaciones en el archivo editado (confirmalas contra la regla; "
			"si el codigo contradice un documento, aplica el protocolo de incoherencias):\n"
			+ "\n".join(hallazgos)
		)
		salida = {
			"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": contexto}
		}
		print(json.dumps(salida))
	return 0


if __name__ == "__main__":
	sys.exit(main())
