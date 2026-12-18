# Motor "antes" del escalón 1

Copia congelada del motor tal como estaba en el commit `e1bbbcd`, justo antes
de migrar la etapa 2 a Pydantic AI:

- `semantic_match.py`: la llamada al LLM armada a mano (mensajes,
  `response_format` json_object, parseo y un reintento), **con** la medición
  de gasto por oferta del paso 0, así los números se comparan contra el motor
  nuevo con la misma vara.
- `esquemas.py`: la versión de ese commit, que todavía tiene
  `parsear_veredicto` (el motor viejo la necesita; la actual ya no).
- `pipeline.py`: sin cambios respecto del actual; está porque `run_evals.py`
  lee de acá las constantes del motor.

Por qué una carpeta y no `git checkout e1bbbcd`: en Windows el clon muestra
cientos de archivos "modificados" por los fines de línea (CRLF/LF), y eso
puede hacer que git se niegue a cambiar de commit. Con `--motor`, el harness
pone esta carpeta primero en el path y usa estos archivos en lugar de los de
la raíz, sin tocar git.

Uso:

    python evals/run_evals.py --por-rubro 2 --motor evals/motor_e1_antes --salida evals/salida_e1_antes

O todo junto (antes, después y comparación): doble clic en
`evals/correr_escalon1.bat`.
