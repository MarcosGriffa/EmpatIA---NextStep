@echo off
rem ======================================================================
rem  Escalon 1 - busqueda de la mejor configuracion del agente
rem
rem  La primera medicion (correr_escalon1.bat) dio que, despues de migrar a
rem  Pydantic AI, el modelo es ~5 pts mas generoso con ofertas malas
rem  (P@5 90 -> 85). Este script mide 4 variantes del motor NUEVO, una por
rem  vez, y compara cada una contra el motor viejo (salida_e1_antes):
rem
rem    v1_sin_framing      sin el mensaje de sistema extra de Pydantic AI
rem    v2_json_nativo      respuesta en JSON en vez de "llamar a una herramienta"
rem    v3_analisis_primero el modelo escribe razones y explicacion ANTES del score
rem    v4_combinado        las tres cosas juntas
rem
rem  Las variantes se eligen con variables de entorno que este script pone
rem  solo mientras corre: el .env y la pagina NO se tocan.
rem
rem  Necesita que exista evals\salida_e1_antes (de la corrida anterior): de
rem  ahi reutiliza la etapa 1 (embeddings), asi no se paga Cohere de nuevo y
rem  la comparacion aisla la etapa 2.
rem
rem  Detalle en evals\salida_e1_variantes_log.txt; resultado en
rem  evals\salida_e1_variantes.txt. Si se corta, volve a hacerle doble clic:
rem  retoma desde donde quedo.
rem ======================================================================

cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set LOG=evals\salida_e1_variantes_log.txt
set RES=evals\salida_e1_variantes.txt

if not exist evals\salida_e1_antes\etapa1.jsonl (
    echo  Falta evals\salida_e1_antes. Corre primero correr_escalon1.bat.
    pause
    exit /b 1
)

echo.
echo  Escalon 1: 4 variantes del motor, aprox. 12 min cada una (50 min total).
echo  Podes minimizar esta ventana, pero NO la cierres hasta que diga LISTO.
echo.
echo ==== %date% %time% - inicio >> "%LOG%"

rem         nombre               modo    orden_de_campos   framing
call :variante v1_sin_framing      tool    score_primero     never
if errorlevel 1 goto fallo
call :variante v2_json_nativo      native  score_primero     ""
if errorlevel 1 goto fallo
call :variante v3_analisis_primero tool    analisis_primero  ""
if errorlevel 1 goto fallo
call :variante v4_combinado        native  analisis_primero  never
if errorlevel 1 goto fallo

echo  Comparando las 4 contra el motor viejo...
echo Comparacion de cada variante contra el motor viejo (salida_e1_antes) > "%RES%"
for %%V in (despues v1_sin_framing v2_json_nativo v3_analisis_primero v4_combinado) do (
    echo.>> "%RES%"
    echo ===================== %%V ===================== >> "%RES%"
    python evals\comparar.py evals\salida_e1_antes evals\salida_e1_%%V >> "%RES%" 2>&1
)

echo ==== %date% %time% - LISTO >> "%LOG%"
echo.
echo  LISTO. Ya podes cerrar esta ventana y avisarle a Claude.
pause
exit /b 0


rem ----------------------------------------------------------------------
rem  :variante NOMBRE MODO ORDEN FRAMING
rem  Prepara la carpeta (copia la etapa 1), fija las variables de la
rem  variante y corre las evals del motor actual.
rem ----------------------------------------------------------------------
:variante
set CARPETA=evals\salida_e1_%1
if not exist %CARPETA% mkdir %CARPETA%
if not exist %CARPETA%\etapa1.jsonl copy /y evals\salida_e1_antes\etapa1.jsonl %CARPETA%\ > nul
if not exist %CARPETA%\cache_embeddings.json copy /y evals\salida_e1_antes\cache_embeddings.json %CARPETA%\ > nul
set LLM_OUTPUT_MODE=%2
set LLM_ORDEN_CAMPOS=%3
rem %~4 saca las comillas: "" deja LLM_FRAMING vacio (= default de la libreria)
set LLM_FRAMING=%~4
echo  [%1] modo=%2 orden=%3 framing=%~4
echo ==== [%1] modo=%2 orden=%3 framing=%~4 >> "%LOG%"
python -u evals\run_evals.py --por-rubro 2 --salida %CARPETA% >> "%LOG%" 2>&1
exit /b %errorlevel%


:fallo
echo ==== %date% %time% - FALLO >> "%LOG%"
echo.
echo  Algo fallo. El detalle esta en %LOG% (Claude lo puede leer).
pause
exit /b 1
