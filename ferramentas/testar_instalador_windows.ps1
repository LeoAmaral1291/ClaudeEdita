# Teste de ponta a ponta do instalador num Windows limpo (GitHub Actions).
# Uso: pwsh ferramentas/testar_instalador_windows.ps1 -Instalador "INSTALAR EDITOR.exe" -Dist dist -Pasta "C:\Teste Instalação\Edição Ação"
param(
    [Parameter(Mandatory)] [string] $Instalador,
    [Parameter(Mandatory)] [string] $Dist,
    [Parameter(Mandatory)] [string] $Pasta
)
$ErrorActionPreference = "Stop"
$falhas = 0
function Ok($m) { Write-Host "OK    $m" }
function Falha($m) { Write-Host "FALHA $m"; $script:falhas++ }
function Conferir($cond, $m) { if ($cond) { Ok $m } else { Falha $m } }
function Etapa($m) { Write-Host ""; Write-Host "==== $m ====" }
$cmd = Join-Path $Pasta "claudeedita.cmd"
$prog = Join-Path $Pasta "programa"
# a saída do comando vai para a tela; a função devolve SÓ o código de saída
function CE { & $cmd @args | Out-Host; return $LASTEXITCODE }
function Atual { (Get-Content (Join-Path $prog "atual.txt") -Raw).Trim() }

Etapa "Instalação silenciosa (variante CPU: o computador do CI não tem placa NVIDIA)"
$drive = (Split-Path $Pasta -Qualifier)
$livre = [math]::Round((Get-PSDrive $drive.TrimEnd(':')).Free / 1GB, 1)
Write-Host "Espaço livre em ${drive}: $livre GB"
$t = Get-Date
$p = Start-Process -FilePath $Instalador -ArgumentList "/S /VARIANTE=cpu /D=$Pasta" -Wait -PassThru
Write-Host "instalador terminou com código $($p.ExitCode) em $([int]((Get-Date) - $t).TotalSeconds) s"
Get-ChildItem (Join-Path $Pasta "registros") -Filter *.log -ErrorAction SilentlyContinue |
    ForEach-Object { Write-Host "---- $($_.Name)"; Get-Content $_.FullName -Tail 60 }
Conferir ($p.ExitCode -eq 0) "instalador silencioso terminou sem erro"
if ($p.ExitCode -ne 0) { exit 1 }
Conferir (Test-Path (Join-Path $prog "versoes\$(Atual)\.completa")) "versão $(Atual) marcada como completa"
Conferir (Test-Path (Join-Path $prog "ffmpeg\ffmpeg.exe")) "FFmpeg fixado instalado em programa\ffmpeg"
$ff = & (Join-Path $prog "ffmpeg\ffmpeg.exe") -version | Select-Object -First 1
Conferir ($ff -match "ffmpeg version 9\.1") "FFmpeg é a versão fixada: $ff"
Conferir (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeEdita") "registrado em Aplicativos instalados (HKCU)"
$menu = Join-Path ([Environment]::GetFolderPath("Programs")) "ClaudeEdita"
$atalhos = Get-ChildItem $menu -Filter *.lnk | ForEach-Object Name
Write-Host "atalhos: $($atalhos -join ', ')"
Conferir ($atalhos.Count -ge 6) "atalhos no menu Iniciar"
Conferir (-not (Test-Path "$env:USERPROFILE\.local\bin\python3.12.exe")) "nenhum Python fora da pasta (sem ~\.local\bin)"
Conferir (-not (Test-Path "HKCU:\Software\Python\Astral")) "nenhum Python registrado no Windows"
$achados = Get-ChildItem (Join-Path $Pasta "registros") -Recurse -Include *.log, *.json, *.txt |
    Select-String -Pattern "gsk_[A-Za-z0-9]"
$achados | ForEach-Object { Write-Host "  achado: $($_.Filename):$($_.LineNumber)" }
Conferir (-not $achados) "registros sem chaves"
Conferir (-not (Test-Path "$env:USERPROFILE\.cache\torch")) "nada baixado para %USERPROFILE%\.cache\torch"
Conferir (-not (Test-Path "$env:USERPROFILE\.cache\huggingface")) "nada baixado para %USERPROFILE%\.cache\huggingface"

Etapa "Lançador e diagnóstico"
Conferir ((CE diagnostico --rapido) -eq 0) "claudeedita.cmd diagnostico --rapido"
CE versoes | Out-Null

Etapa "Atualização para 0.1.1"
$zip1 = Join-Path $Dist "claudeedita-0.1.1.zip"
Conferir ((CE atualizar --arquivo $zip1) -eq 0) "atualizar"
Conferir ((Atual) -eq "0.1.1") "agora em 0.1.1"
Conferir ((CE diagnostico --rapido) -eq 0) "diagnóstico na 0.1.1"

Etapa "Atualização para 0.1.2 interrompida à força (taskkill /F /T)"
$zip2 = Join-Path $Dist "claudeedita-0.1.2.zip"
$proc = Start-Process -FilePath $cmd -ArgumentList "atualizar --arquivo `"$zip2`"" -PassThru -NoNewWindow
$venv = Join-Path $prog "versoes\0.1.2\.venv"
for ($i = 0; $i -lt 600 -and -not (Test-Path $venv); $i++) { Start-Sleep -Milliseconds 200 }
Start-Sleep -Seconds 3
& taskkill /F /T /PID $proc.Id | Out-Null
Start-Sleep -Seconds 2
Conferir ((Atual) -eq "0.1.1") "depois de matar: atual.txt continua 0.1.1"
Conferir (-not (Test-Path (Join-Path $prog "versoes\0.1.2\.completa"))) "0.1.2 ficou incompleta (sem a marca)"
Conferir ((CE diagnostico --rapido) -eq 0) "o editor continua funcionando na 0.1.1"
Conferir ((CE atualizar --arquivo $zip2) -eq 0) "repetir a atualização recupera sozinha (trava abandonada liberada)"
Conferir ((Atual) -eq "0.1.2") "agora em 0.1.2"

Etapa "Falha simulada no autoteste (0.1.3)"
$zip3 = Join-Path $Dist "claudeedita-0.1.3.zip"
$env:CLAUDEEDITA_FALHAR_EM = "autoteste"
Conferir ((CE atualizar --arquivo $zip3) -ne 0) "atualização reprovada devolve erro"
Remove-Item Env:CLAUDEEDITA_FALHAR_EM
Conferir ((Atual) -eq "0.1.2") "continua em 0.1.2"
Conferir (-not (Test-Path (Join-Path $prog "versoes\0.1.3"))) "pasta da 0.1.3 apagada"

Etapa "Pacote adulterado"
$ruim = Join-Path $env:RUNNER_TEMP "adulterado\claudeedita-0.1.4.zip"
New-Item -ItemType Directory -Force (Split-Path $ruim) | Out-Null
Copy-Item $zip3 $ruim
"0000000000000000000000000000000000000000000000000000000000000000  claudeedita-0.1.4.zip" |
    Set-Content (Join-Path (Split-Path $ruim) "SHA256SUMS")
Conferir ((CE atualizar --arquivo $ruim) -ne 0) "pacote que não confere é recusado"
Conferir ((Atual) -eq "0.1.2") "nada mudou"

Etapa "atual.txt apontando para versão incompleta: o lançador cai na anterior"
New-Item -ItemType Directory -Force (Join-Path $prog "versoes\9.9.9") | Out-Null
Copy-Item (Join-Path $prog "atual.txt") (Join-Path $prog "atual.bak")
Set-Content (Join-Path $prog "atual.txt") "9.9.9" -NoNewline
Conferir ((CE diagnostico --rapido) -eq 0) "lançador usou a anterior"
Move-Item -Force (Join-Path $prog "atual.bak") (Join-Path $prog "atual.txt")
Remove-Item -Recurse -Force (Join-Path $prog "versoes\9.9.9")

Etapa "Voltar versão anterior"
Conferir ((CE voltar-versao) -eq 0) "voltar-versao"
Conferir ((Atual) -eq "0.1.1") "agora em 0.1.1"
Conferir ((CE diagnostico --rapido) -eq 0) "diagnóstico depois de voltar"

Etapa "Desinstalação (silenciosa: mantém modelos e chave)"
$proj = Join-Path $Pasta "Projetos\Meu vídeo_20261208"
New-Item -ItemType Directory -Force $proj | Out-Null
Set-Content (Join-Path $proj "original.mp4") "video de teste"
$py = Join-Path $prog "versoes\$(Atual)\.venv\Scripts\python.exe"
& $py -c "import keyring; keyring.set_password('ClaudeEdita', 'GROQ_API_KEY', 'chave-falsa-do-ci')"
$desinst = Join-Path $Pasta "Desinstalar ClaudeEdita.exe"
$u = Start-Process -FilePath $desinst -ArgumentList "/S _?=$Pasta" -Wait -PassThru
Conferir ($u.ExitCode -eq 0) "desinstalador terminou (código $($u.ExitCode))"
Conferir ((Get-Content (Join-Path $proj "original.mp4")) -eq "video de teste") "projeto e vídeo preservados"
Conferir (Test-Path (Join-Path $Pasta "modelos\faster-whisper-large-v3\model.bin")) "modelos preservados (resposta padrão: Não)"
Conferir (-not (Test-Path $prog)) "pasta programa removida"
Conferir (-not (Test-Path (Join-Path $Pasta "dados"))) "pasta dados removida"
Conferir (-not (Test-Path (Join-Path $Pasta "config.json"))) "config.json removido"
Conferir (-not (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeEdita")) "registro do Windows limpo"
Conferir (-not (Test-Path $menu)) "atalhos removidos"
$cred = & cmdkey /list | Select-String "ClaudeEdita"
Conferir ($null -ne $cred) "chave da Groq preservada no Gerenciador de Credenciais"
& cmdkey /delete:"GROQ_API_KEY@ClaudeEdita" | Out-Null

Write-Host ""
if ($falhas) { Write-Host "$falhas FALHA(S)"; exit 1 }
Write-Host "TUDO OK"
exit 0
