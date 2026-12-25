@echo off
rem ======================================================================
rem  Escalon 2 - el motor contra avisos REALES (los de tus reportes)
rem
rem  Por que existe: en el dataset sintetico el motor nuevo y el viejo
rem  empataron. El sintetico ya no alcanza para ver diferencias: aca se mide
rem  contra los avisos que el asistente te mostro, te mando o descarto, y
rem  contra tus propias elecciones.
rem
rem  Necesita, en evals\datos_privados\ (carpeta que git ignora):
rem    inventario.json        lo arma evals\armar_dataset_real.py
rem    rescate_*.json         textos completos rescatados de cada portal
rem    CV_Marcos_Griffa.pdf   tu CV actual
rem    Dataset_avisos.jsonl   (opcional) lo que guarda el asistente diario
rem
rem  Corre, en orden:
rem    1. preparar_dataset_real.py  arma cvs/ofertas/etiquetas
rem    2. actual   motor de hoy (JSON nativo, razonamiento low)
rem    3. antes    motor viejo (evals\motor_e1_antes), para comparar
rem  En los dos el LLM lee TODOS los avisos (--todas), no solo los 10 que
rem  veria la web, para ver que puntaje les pone a los descartados.
rem
rem  Son unas 350 llamadas en total: tarda unos 15-20 minutos y cuesta
rem  centavos. Resultado en evals\datos_privados\comparacion_e2.txt. Si se
rem  corta, volve a hacerle doble clic: retoma desde donde quedo.
rem ======================================================================

cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set PRIV=evals\datos_privados
set LOG=%PRIV%\salida_e2_log.txt
set RES=%PRIV%\comparacion_e2.txt

echo.
echo  Escalon 2: motor actual y motor viejo contra tus avisos reales.
echo  Tarda unos 15-20 minutos. Podes minimizar esta ventana, pero NO la
echo  cierres hasta que diga LISTO.
echo.
echo ==== %date% %time% - inicio >> "%LOG%"

set EXPLAIN_REASONING_EFFORT=low
set LLM_OUTPUT_MODE=
set LLM_PROMPT=
set LLM_FRAMING=

echo  [1/3] armando el dataset...
python -u evals\preparar_dataset_real.py >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

echo  [2/3] motor actual...
echo ==== [actual] >> "%LOG%"
python -u evals\run_evals.py --datos %PRIV% --todas --salida %PRIV%\salida_actual >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

rem El motor viejo usa los mismos embeddings: se copian para no pagar Cohere
rem dos veces (la etapa 1 es igual en los dos motores).
if not exist %PRIV%\salida_antes mkdir %PRIV%\salida_antes
if not exist %PRIV%\salida_antes\etapa1.jsonl copy /y %PRIV%\salida_actual\etapa1.jsonl %PRIV%\salida_antes\ > nul
if not exist %PRIV%\salida_antes\cache_embeddings.json copy /y %PRIV%\salida_actual\cache_embeddings.json %PRIV%\salida_antes\ > nul

echo  [3/3] motor viejo...
echo ==== [antes] >> "%LOG%"
python -u evals\run_evals.py --datos %PRIV% --todas --motor evals\motor_e1_antes --salida %PRIV%\salida_antes >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

echo ===== MOTOR ACTUAL ===== > "%RES%"
type %PRIV%\salida_actual\reporte_real.md >> "%RES%"
echo. >> "%RES%"
echo ===== MOTOR VIEJO ===== >> "%RES%"
type %PRIV%\salida_antes\reporte_real.md >> "%RES%"

echo.
echo  LISTO. Resultado en %RES%
echo ==== %date% %time% - listo >> "%LOG%"
pause
exit /b 0

:fallo
echo.
echo  Se corto. El detalle esta en %LOG%.
echo  Volve a hacerle doble clic: retoma desde donde quedo.
echo ==== %date% %time% - corte >> "%LOG%"
pause
exit /b 1
