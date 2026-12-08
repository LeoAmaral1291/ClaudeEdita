@echo off
rem Lancador do ClaudeEdita. Usa a versao de programa\atual.txt se ela estiver
rem completa (marca .completa); senao, a de programa\anterior.txt. Assim uma
rem atualizacao interrompida nunca deixa o editor apontando para algo pela metade.
setlocal EnableExtensions DisableDelayedExpansion
set "CE_RAIZ=%~dp0"
set "CE_RAIZ=%CE_RAIZ:~0,-1%"
set "CE_PROG=%CE_RAIZ%\programa"
set "CE_VER="
if exist "%CE_PROG%\atual.txt" set /p CE_VER=<"%CE_PROG%\atual.txt"
if not defined CE_VER goto anterior
if exist "%CE_PROG%\versoes\%CE_VER%\.completa" goto achou
:anterior
set "CE_VER="
if exist "%CE_PROG%\anterior.txt" set /p CE_VER=<"%CE_PROG%\anterior.txt"
if not defined CE_VER goto nenhuma
if exist "%CE_PROG%\versoes\%CE_VER%\.completa" goto achou
:nenhuma
echo FALHA Nenhuma versao completa do ClaudeEdita foi encontrada em "%CE_PROG%".
echo Abra o atalho "ClaudeEdita - Instalador" no menu Iniciar para concluir a instalacao.
exit /b 3
:achou
set "CLAUDEEDITA_DADOS=%CE_RAIZ%"
set "CLAUDEEDITA_UV=%CE_PROG%\uv.exe"
set "HF_HOME=%CE_RAIZ%\dados\hf"
set "TORCH_HOME=%CE_RAIZ%\dados\torch"
set "TEMP=%CE_RAIZ%\dados\temp"
set "TMP=%CE_RAIZ%\dados\temp"
set "XDG_CACHE_HOME=%CE_RAIZ%\dados\cache"
set "MPLCONFIGDIR=%CE_RAIZ%\dados\matplotlib"
if not exist "%CE_RAIZ%\dados\temp" mkdir "%CE_RAIZ%\dados\temp"
set "PYTHONUTF8=1"
set "PATH=%CE_PROG%\ffmpeg;%PATH%"
"%CE_PROG%\versoes\%CE_VER%\.venv\Scripts\python.exe" -m claudeedita.cli %*
exit /b %ERRORLEVEL%
