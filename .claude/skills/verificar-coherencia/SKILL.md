---
name: verificar-coherencia
description: Audita este repositorio buscando contradicciones entre CLAUDE.md, docs/DESIGN.md y el código. Muestra las candidatas y solo registra en INCOHERENCIAS.md las que el usuario confirma.
disable-model-invocation: true
---

1. **Pasada determinista.** Corré
   `powershell -NoProfile -ExecutionPolicy Bypass -File .claude/hooks/chequeos-reglas.ps1 -Todos`.
2. **Conocidas.** Si existe `INCOHERENCIAS.md`, juntá los títulos de todas sus entradas.
3. **Pasada semántica.** Lanzá el agente `auditor-coherencia` con la lista de conocidas.
4. **Consolidá.** Uní los hallazgos, quitá duplicados y lo ya registrado, y comprobá una cita de
   cada candidata contra el archivo.
5. **Presentá, no registres.** Mostrá una lista numerada: título, las dos citas con su ubicación,
   opciones y recomendación. Después pará y esperá.
6. **Registrá solo lo confirmado** con el procedimiento de la skill `incoherencia` (crea
   `INCOHERENCIAS.md` si no existe).

Nunca resuelvas una incoherencia ni cambies código o documentos desde esta skill.
