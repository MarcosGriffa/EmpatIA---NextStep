@echo off
rem ======================================================================
rem  Escalon 1b - que el motor nuevo sea MEJOR que el viejo
rem
rem  Por que existe: con 16 CVs el ruido entre dos corridas identicas era de
rem  ~4 pts de Precision@5, demasiado para distinguir una mejora real. Aca
rem  se mide con los 40 CVs del dataset (unas 1.300 llamadas por motor) y se
rem  vuelve a medir el motor viejo en la misma tanda, para que la
rem  comparacion sea justa.
rem
rem  Corre, en orden:
rem    antes40         motor viejo (evals\motor_e1_antes), razonamiento low
rem    base40          motor nuevo con su default: JSON nativo, razonamiento low
rem    va_razona       JSON nativo + razonamiento medium
rem    vb_estricto     + prompt con reglas para no inflar scores
rem    vc_ejemplos     + 3 ejemplos resueltos en el prompt
rem
rem  Las variantes se eligen con variables de entorno que este script pone
rem  solo mientras corre: el .env y la pagina NO se tocan.
rem
rem  Tarda unas 2,5 a 3 horas (las variantes con mas razonamiento son mas
rem  lentas) y cuesta centavos. Detalle en evals\salida_e1b_log.txt;
rem  resultado en evals\salida_e1b_comparacion.txt. Si se corta, volve a
rem  hacerle doble clic: retoma desde donde quedo.
rem ======================================================================

cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set LOG=evals\salida_e1b_log.txt
set RES=evals\salida_e1b_comparacion.txt

echo.
echo  Escalon 1b: 5 motores x 40 CVs. Tarda unas 2,5-3 horas.
echo  Podes minimizar esta ventana, pero NO la cierres ni dejes que la
echo  compu se suspenda hasta que diga LISTO.
echo.
echo ==== %date% %time% - inicio >> "%LOG%"

rem Las variables que no fija cada corrida, vacias (= default del motor).
set LLM_FRAMING=

rem 1) Motor viejo. Arranca con la etapa 1 de los 16 CVs ya calculada y
rem    completa los 24 que faltan (unica vez que se paga Cohere).
if not exist evals\salida_e1b_antes40 mkdir evals\salida_e1b_antes40
if not exist evals\salida_e1b_antes40\etapa1.jsonl copy /y evals\salida_e1_antes\etapa1.jsonl evals\salida_e1b_antes40\ > nul
if not exist evals\salida_e1b_antes40\cache_embeddings.json copy /y evals\salida_e1_antes\cache_embeddings.json evals\salida_e1b_antes40\ > nul
set EXPLAIN_REASONING_EFFORT=low
set LLM_OUTPUT_MODE=
set LLM_PROMPT=
echo  [antes40] motor viejo, razonamiento low
echo ==== [antes40] motor viejo low >> "%LOG%"
python -u evals\run_evals.py --por-rubro 5 --motor evals\motor_e1_antes --salida evals\salida_e1b_antes40 >> "%LOG%" 2>&1
if errorlevel 1 goto fallo

rem         nombre        modo    razonamiento  prompt
call :variante base40       native  low           base
if errorlevel 1 goto fallo
call :variante va_razona    native  medium        base
if errorlevel 1 goto fallo
call :variante vb_estricto  native  medium        estricto
if errorlevel 1 goto fallo
call :variante vc_ejemplos  native  medium        ejemplos
if errorlevel 1 goto fallo

echo  Comparando contra el motor viejo...
echo Comparacion de cada variante contra el motor viejo (salida_e1b_antes40), 40 CVs > "%RES%"
for %%V in (base40 va_razona vb_estricto vc_ejemplos) do (
    echo.>> "%RES%"
    echo ===================== %%V ===================== >> "%RES%"
    python evals\comparar.py evals\salida_e1b_antes40 evals\salida_e1b_%%V >> "%RES%" 2>&1
)

echo ==== %date% %time% - LISTO >> "%LOG%"
echo.
echo  LISTO. Ya podes cerrar esta ventana y avisarle a Claude.
pause
exit /b 0


rem ----------------------------------------------------------------------
rem  :variante NOMBRE MODO RAZONAMIENTO PROMPT
rem  Copia la etapa 1 del motor viejo (es la misma para todos) y corre las
rem  evals del motor actual con esa configuracion.
rem ----------------------------------------------------------------------
:variante
set CARPETA=evals\salida_e1b_%1
if not exist %CARPETA% mkdir %CARPETA%
if not exist %CARPETA%\etapa1.jsonl copy /y evals\salida_e1b_antes40\etapa1.jsonl %CARPETA%\ > nul
if not exist %CARPETA%\cache_embeddings.json copy /y evals\salida_e1b_antes40\cache_embeddings.json %CARPETA%\ > nul
set LLM_OUTPUT_MODE=%2
set EXPLAIN_REASONING_EFFORT=%3
set LLM_PROMPT=%4
echo  [%1] modo=%2 razonamiento=%3 prompt=%4
echo ==== [%1] modo=%2 razonamiento=%3 prompt=%4 >> "%LOG%"
python -u evals\run_evals.py --por-rubro 5 --salida %CARPETA% >> "%LOG%" 2>&1
exit /b %errorlevel%


:fallo
echo ==== %date% %time% - FALLO >> "%LOG%"
echo.
echo  Algo fallo. El detalle esta en %LOG% (Claude lo puede leer).
pause
exit /b 1
