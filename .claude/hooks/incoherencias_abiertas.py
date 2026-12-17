"""SessionStart: lista las entradas ABIERTA del INCOHERENCIAS.md global del sistema.

El registro vive en el repositorio de sistema `nurtricenter-doc-mod-6`, clonado al lado de este
(INC-3, opción A). Si no está clonado o el archivo aún no existe, el hook no dice nada.
Multiplataforma (Windows, macOS, Linux): solo usa la biblioteca estándar.
"""

import json
import re
import sys
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parents[3] / "nurtricenter-doc-mod-6" / "INCOHERENCIAS.md"

ENTRADA = re.compile(
	r"^### (?P<titulo>[^\r\n]+)(?P<cuerpo>.*?)(?=^#{2,3} |\Z)", re.MULTILINE | re.DOTALL
)
ABIERTA = re.compile(r"Estado:\*\*\s*ABIERTA")


def main() -> int:
	if not ARCHIVO.is_file():
		return 0
	# La plantilla dentro de <!-- --> usa los mismos campos que una entrada real: se quita antes.
	contenido = re.sub(r"<!--.*?-->", "", ARCHIVO.read_text(encoding="utf-8"), flags=re.DOTALL)
	abiertas = [
		f"- {m['titulo'].strip()}"
		for m in ENTRADA.finditer(contenido)
		if ABIERTA.search(m["cuerpo"])
	]
	if abiertas:
		contexto = (
			f"ATENCION: hay {len(abiertas)} incoherencia(s) ABIERTA(s) en INCOHERENCIAS.md:\n"
			+ "\n".join(abiertas)
			+ "\nLeelas antes de escribir codigo que dependa de esos puntos. "
			"Solo el usuario las resuelve (CLAUDE.md, protocolo de incoherencias)."
		)
		salida = {
			"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": contexto}
		}
		print(json.dumps(salida))
	return 0


if __name__ == "__main__":
	sys.exit(main())
