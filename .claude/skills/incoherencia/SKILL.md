---
name: incoherencia
description: Registra una incoherencia entre CLAUDE.md, docs/DESIGN.md y el código de este repositorio en el INCOHERENCIAS.md global del repositorio de sistema nurtricenter-sistema-mod-6, creando el archivo si todavía no existe.
argument-hint: "[descripción breve]"
disable-model-invocation: true
---

Posible incoherencia: **$ARGUMENTS**

1. Localizá las dos afirmaciones que chocan y citalas textualmente con su archivo y sección.
   Las fuentes son `CLAUDE.md` (reglas comunes), `docs/DESIGN.md` y el código de este repositorio.
2. Decí cuál manda: las reglas comunes de `CLAUDE.md` sobre `docs/DESIGN.md`, y el código es la
   verdad cuando un documento lo contradice (G3): se corrige uno de los dos.
3. Si el punto toca código ya escrito, decí qué hace el código hoy.
4. El registro es el `INCOHERENCIAS.md` global del repositorio de sistema `nurtricenter-sistema-mod-6` (clonado al lado de este: `../nurtricenter-sistema-mod-6/INCOHERENCIAS.md`): uno solo para todos los servicios.
   Si no existe, crealo con la plantilla de abajo. Agregá la entrada en `## Abiertas` con el siguiente
   `INC-<n>` correlativo de todo el archivo (el primero es `INC-1`), el nombre del servicio en el título
   y estado ABIERTA.
5. Empezá la respuesta con `⚠ INC-<n>` y dá las opciones con tu recomendación y su motivo técnico.

No la resuelvas ni cambies código por esto. Cuando el usuario decida, anotá su decisión en la entrada
y pasala a `## Resueltas` con estado RESUELTA.

## Plantilla de `INCOHERENCIAS.md`

```markdown
# Incoherencias

Registro global del sistema: contradicciones entre documentos y código de cualquier servicio o del gateway.
Solo el usuario las resuelve. Las rutas son relativas a la raíz de `nurtricenter-sistema-mod-6`.

<!--
### INC-<n> · <servicio> · <título en una línea>
- **Fuente A dice:** <cita textual + archivo y sección>
- **Fuente B dice:** <cita textual + archivo y sección>
- **Por qué no puedo continuar:** <qué decisión concreta bloquea>
- **Opciones:** A) … B) …
- **Recomendación:** <una, con motivo técnico>
- **Decisión del usuario:** <fecha y opción, cuando la haya>
- **Estado:** <ABIERTA o RESUELTA — opción X>
-->

## Abiertas

## Resueltas
```
