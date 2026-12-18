@echo off
rem ======================================================================
rem  Escalon 1 - medicion ANTES / DESPUES de migrar la etapa 2 a Pydantic AI
rem
rem  Que hace, en orden:
rem    1. Corre las evals con el motor viejo (evals\motor_e1_antes).
rem    2. Copia la etapa 1 (embeddings) a la carpeta del motor nuevo: la
rem       etapa 1 no cambio, asi que no se vuelve a pagar Cohere y la
rem       comparacion aisla solo la etapa 2.
rem    3. Corre las evals con el motor actual (Pydantic AI).
rem    4. Compara y guarda el resultado en evals\salida_e1_comparacion.txt.
rem
rem  Todo el detalle va a evals\salida_e1_log.txt (Claude lo lee desde ahi).
rem  Si se corta (internet, limite diario de Groq), volve a hacerle doble
rem  clic: run_evals.py retoma desde donde quedo, no repite lo ya hecho.
rem
rem  Usa tus claves del .env de la raiz del repo, como en produccion.
rem ======================================================================

rem Nos paramos en la raiz del repo (este archivo esta en evals\).
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set LOG=evals\salida_e1_log.txt

echo.
echo  Escalon 1: medicion antes / despues
echo  Tarda un buen rato (aprox. 30-40 min por motor). Podes minimizar
echo  esta ventana, pero NO la cierres hasta que diga LISTO.
echo.

echo ==== %date% %time% - inicio >> "%LOG%"

echo  [1/3] Motor ANTES (llamada armada a mano)...
echo ==== [1/3] motor antes >> "%LOG%"
python -u evals\run_evals.py --por-rubro 2 --motor evals\motor_e1_antes --salida evals\salida_e1_antes >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

if not exist evals\salida_e1_despues mkdir evals\salida_e1_despues
copy /y evals\salida_e1_antes\etapa1.jsonl evals\salida_e1_despues\ > nul
copy /y evals\salida_e1_antes\cache_embeddings.json evals\salida_e1_despues\ > nul

echo  [2/3] Motor DESPUES (Pydantic AI)...
echo ==== [2/3] motor despues >> "%LOG%"
python -u evals\run_evals.py --por-rubro 2 --salida evals\salida_e1_despues >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

echo  [3/3] Comparando...
echo ==== [3/3] comparacion >> "%LOG%"
python evals\comparar.py evals\salida_e1_antes evals\salida_e1_despues > evals\salida_e1_comparacion.txt 2>&1
type evals\salida_e1_comparacion.txt

echo ==== %date% %time% - LISTO >> "%LOG%"
echo.
echo  LISTO. Ya podes cerrar esta ventana.
pause
exit /b 0

:fallo
echo ==== %date% %time% - FALLO >> "%LOG%"
echo.
echo  Algo fallo. El detalle esta en %LOG% (Claude lo puede leer).
pause
exit /b 1
