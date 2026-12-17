// lint-staged agrega los archivos del stage al final de cada comando y vuelve a stagear lo corregido.
// Orden: `check --fix` primero (reordena imports) y `format` después; al revés queda sin formato.
export default {
	'*.py': ['uv run ruff check --fix', 'uv run ruff format'],
};
