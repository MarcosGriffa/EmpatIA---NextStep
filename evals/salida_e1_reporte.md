# Escalón 1 — migración de la etapa 2 a Pydantic AI: mediciones

Mismo modelo (openai/gpt-oss-120b), mismo proveedor (OpenRouter → DeepInfra),
misma etapa 1 (embeddings reutilizados), 16 CVs (2 por rubro) × 200 ofertas,
529 llamadas por motor. "Antes" = `evals/motor_e1_antes` (llamada armada a
mano, `response_format=json_object`).

## 1. Primera medición (18/12/2026)

| Métrica | Antes | Después (Pydantic AI, ToolOutput) |
|---|---|---|
| nDCG@10 (%) | 88,2 | 86,4 |
| Precisión@5 (%) | 90,0 | 85,0 |
| Correlación score ↔ relevancia | 0,786 | 0,777 |
| Variación al repetir (pts) | 1,4 | 3,2 |
| Costo por búsqueda (USD) | 0,0085 | 0,0090 |
| Respuestas válidas de una | 100 % | 100 % |

La migración no rompió nada (0 errores, 0 reintentos), pero el modelo quedó
más generoso con las ofertas malas.

## 2. Variantes (22/12/2026)

Score promedio que el modelo le da a cada oferta según su relevancia
etiquetada (0 = no relevante … 3 = ideal), y separación entre buenas (2-3) y
malas (0-1):

| Variante | Rel. 0 | Rel. 1 | Rel. 2 | Rel. 3 | Separación | Tokens de razonamiento | Tokens de entrada |
|---|---|---|---|---|---|---|---|
| Motor viejo | 14,8 | 36,8 | 76,4 | 90,6 | **58,5** | 28 | 693 |
| Pydantic AI, herramienta (1ª medición) | 19,8 | 41,7 | 75,4 | 89,2 | 52,4 | 15 | 812 |
| v1 sin mensaje extra | 19,9 | 41,7 | 76,4 | 89,0 | 52,9 | 13 | 813 |
| **v2 JSON nativo** | **16,7** | **38,4** | 74,6 | 90,2 | **55,4** | **28** | **670** |
| v3 análisis antes que el score | 28,7 | 52,3 | 76,8 | 84,9 | 42,3 | 8 | 842 |
| v4 combinado (v1+v2+v3) | 18,5 | 39,0 | 75,8 | 87,4 | 53,8 | 29 | 691 |

Conclusiones:

- **Ruido:** la 1ª medición y v1 resultaron ser la misma configuración (el
  mensaje extra no se mandaba: mismos tokens). Entre esas dos corridas, la
  P@5 varió 3,8 pts y cada par CV–oferta 3,5 pts. Con 16 CVs, diferencias de
  ±4 en P@5 son ruido.
- **Causa de la regresión:** el formato "por herramienta" (ToolOutput). Con
  él, el modelo razona la mitad y puntúa más alto lo que no sirve. JSON
  nativo recupera el razonamiento y casi toda la calibración, y lee ~140
  tokens menos por llamada.
- **"Análisis antes que el score" empeora:** el modelo razona todavía menos
  (8 tokens) y es el más generoso de todos. Se descartó.

Decisión (23/12/2026): JSON nativo pasa a ser el default; se saca la variante
"análisis primero". Siguiente paso: superar al motor viejo, no sólo igualarlo
(ver `correr_escalon1b.bat`: 40 CVs, motor viejo re-medido, más razonamiento
y prompt más estricto).
