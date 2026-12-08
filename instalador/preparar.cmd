@echo off
rem Chamado pelo instalador: instala o Python 3.12 (dentro da pasta do editor)
rem e as bibliotecas basicas da versao %1, para abrir a janela INSTALAR EDITOR.
rem Tudo fica em <pasta>\programa: nada vai para o disco C: nem para o registro.
setlocal EnableExtensions DisableDelayedExpansion
set "CE_PROG=%~dp0"
set "CE_PROG=%CE_PROG:~0,-1%"
for %%I in ("%CE_PROG%\..") do set "CE_RAIZ=%%~fI"
set "CE_VER=%~1"
if not defined CE_VER exit /b 10
set "UV_CACHE_DIR=%CE_PROG%\cache"
set "UV_PYTHON_INSTALL_DIR=%CE_PROG%\python"
set "UV_PYTHON_BIN_DIR=%CE_PROG%\python\bin"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_LINK_MODE=hardlink"
set "UV_NO_PROGRESS=1"
set "CLAUDEEDITA_DADOS=%CE_RAIZ%"
rem temporarios do uv tambem dentro da pasta (nada no TEMP do Windows)
if not exist "%CE_RAIZ%\dados\temp" mkdir "%CE_RAIZ%\dados\temp"
set "TEMP=%CE_RAIZ%\dados\temp"
set "TMP=%CE_RAIZ%\dados\temp"
if not exist "%CE_RAIZ%\registros" mkdir "%CE_RAIZ%\registros"
set "CE_LOG=%CE_RAIZ%\registros\preparar.log"
echo ==== %DATE% %TIME% versao %CE_VER% >> "%CE_LOG%"
"%CE_PROG%\uv.exe" --version >> "%CE_LOG%" 2>&1 || exit /b 11
"%CE_PROG%\uv.exe" python install 3.12 --no-bin --no-registry >> "%CE_LOG%" 2>&1 || exit /b 12
"%CE_PROG%\uv.exe" sync --locked --no-dev --python 3.12 --project "%CE_PROG%\versoes\%CE_VER%" >> "%CE_LOG%" 2>&1 || exit /b 13
echo ok >> "%CE_LOG%"
exit /b 0
