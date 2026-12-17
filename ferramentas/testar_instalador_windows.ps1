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

# o que existe fora da pasta ANTES de instalar (para provar que nada novo aparece lá)
$fora = @($env:USERPROFILE, $env:APPDATA, $env:LOCALAPPDATA, $env:TEMP)
function Retrato { $fora | ForEach-Object { Get-ChildItem -Force $_ -ErrorAction SilentlyContinue | ForEach-Object FullName } }
# ruído da própria máquina do GitHub (Firefox da imagem do runner); aparece no log com o conteúdo
$ruidoRunner = '\\AppData\\(Roaming|Local)\\Mozilla$'
function Novos($rotulo) {
    $n = @(Retrato | Where-Object { $antes -notcontains $_ })
    foreach ($i in $n) {
        Write-Host "  novo: $i (criado $((Get-Item -Force $i).CreationTime.ToString('HH:mm:ss')))"
        Get-ChildItem -Force -Recurse $i -ErrorAction SilentlyContinue | Select-Object -First 8 |
            ForEach-Object { Write-Host "      $($_.FullName)" }
    }
    $nossos = @($n | Where-Object { $_ -notmatch $ruidoRunner })
    $ignorados = $n.Count - $nossos.Count
    if ($ignorados) { Write-Host "  ($ignorados item(ns) do Firefox do runner, fora do editor)" }
    Conferir ($nossos.Count -eq 0) $rotulo
}
$antes = @(Retrato)
$claude = Get-Command claude -ErrorAction SilentlyContinue
Write-Host "Claude Code: $(if ($claude) { $claude.Source } else { 'não instalado' })"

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

Etapa "Plugin do Claude Code (configuração isolada em $env:CLAUDE_CONFIG_DIR)"
$plug = Join-Path $prog "plugin"
Conferir (Test-Path (Join-Path $plug "commands\transcrever.md")) "plugin gerado dentro da pasta"
# as chamadas do PRÓPRIO teste ao Claude Code usam outro TEMP, para não se confundirem
# com o que o editor deixa (ou não) no TEMP do Windows
$tempWindows = $env:TEMP
$env:TEMP = $env:TMP = Join-Path $env:RUNNER_TEMP "temp-do-teste"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
if ($claude) {
    $lista = & claude plugin list 2>&1 | Out-String
    Write-Host $lista
    Conferir ($lista -match "claudeedita@claudeedita-local") "instalador registrou o plugin no Claude Code"
    $det = & claude plugin details claudeedita@claudeedita-local 2>&1 | Out-String
    Write-Host $det
    Conferir (($det -match "diagnostico") -and ($det -match "transcrever") -and ($det -match "editar") -and ($det -match "exportar")) "Claude Code vê os 4 comandos"
    & claude plugin validate --strict $plug | Out-Host
    Conferir ($LASTEXITCODE -eq 0) "plugin válido (validate --strict)"
} else { Falha "Claude Code não instalado no CI" }
$env:TEMP = $env:TMP = $tempWindows
$mdTxt = Get-Content (Join-Path $plug "commands\diagnostico.md") -Raw -Encoding utf8
Conferir ($mdTxt.Contains(('"' + $cmd.Replace('\', '/') + '"'))) "comando aponta para o lançador desta instalação"

Etapa "Git Bash executa o lançador do jeito que o comando do plugin manda"
$bash = "C:\Program Files\Git\bin\bash.exe"
$sh = Join-Path $env:RUNNER_TEMP "lancar.sh"
[IO.File]::WriteAllText($sh, "`"$($cmd.Replace('\', '/'))`" versoes`n", (New-Object Text.UTF8Encoding $false))
$saidaBash = & $bash $sh 2>&1 | Out-String
Write-Host $saidaBash
Conferir (($LASTEXITCODE -eq 0) -and ($saidaBash -match [regex]::Escape((Atual)))) "Git Bash rodou claudeedita.cmd (caminho com espaço e acento)"

Etapa "Transcrição de um vídeo (o que /claudeedita:transcrever executa)"
$video = Join-Path $env:RUNNER_TEMP "Vídeo de teste.mp4"
$ffexe = Join-Path $prog "ffmpeg\ffmpeg.exe"
& $ffexe -v error -y -f lavfi -i "color=c=gray:s=1280x720:r=30" -i (Join-Path $Pasta "registros\audio-teste.wav") -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac $video
$hashAntes = (Get-FileHash $video).Hash
Conferir ((CE transcrever $video --motor local-large --sem-alinhar) -eq 0) "transcrever (motor local, sem chave da Groq)"
$txt = Get-ChildItem (Join-Path $Pasta "Projetos") -Recurse -Filter transcricao.txt | Select-Object -First 1
Conferir ($null -ne $txt) "transcricao.txt criado dentro de Projetos"
if ($txt) {
    $conteudo = Get-Content $txt.FullName -Raw -Encoding utf8
    Write-Host $conteudo
    Conferir ($conteudo -match "\[00:0\d\] \S") "texto com tempos"
    Conferir (Test-Path (Join-Path $txt.DirectoryName "transcricao.json")) "transcricao.json ao lado"
}
Conferir ((Get-FileHash $video).Hash -eq $hashAntes) "vídeo original intacto"

Etapa "Edição: preparar, plano, prévia e vídeo final (o que /claudeedita:editar executa)"
$ffprobe = Join-Path $prog "ffmpeg\ffprobe.exe"
function Tamanho($arq) { (& $ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0 $arq | Out-String).Trim() }
Conferir (Test-Path (Join-Path $Pasta "modelos\yunet-rosto\face_detection_yunet_2023mar.onnx")) "modelo de rosto (YuNet) instalado"
$longo = Join-Path $env:RUNNER_TEMP "Entrevista de teste.mp4"
& $ffexe -v error -y -f lavfi -i "color=c=gray:s=1280x720:r=30" -stream_loop 3 -i (Join-Path $Pasta "registros\audio-teste.wav") -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac $longo
$hashLongo = (Get-FileHash $longo).Hash
Conferir ((CE preparar $longo --motor local-large) -eq 0) "preparar (transcrição + roteiro numerado)"
$proj = Get-ChildItem (Join-Path $Pasta "Projetos") -Directory | Where-Object { Test-Path (Join-Path $_.FullName "trabalho\roteiro.txt") } |
    Sort-Object LastWriteTime | Select-Object -Last 1
Conferir ($null -ne $proj) "projeto com roteiro.txt"
if ($proj) {
    $pp = $proj.FullName
    Get-Content (Join-Path $pp "trabalho\roteiro.txt") -Encoding utf8 | Select-Object -First 8 | ForEach-Object { Write-Host "  $_" }
    $tr = Get-Content (Join-Path $pp "trabalho\transcricao.json") -Raw -Encoding utf8 | ConvertFrom-Json
    $n = ($tr.segmentos | ForEach-Object { $_.palavras.Count } | Measure-Object -Sum).Sum
    # o que o usuário faria: confirmar as palavras duvidosas importantes antes de usar
    $an = Get-Content (Join-Path $pp "trabalho\analise.json") -Raw -Encoding utf8 | ConvertFrom-Json
    $imp = @($an.duvidosas | Where-Object { $_.importante })
    foreach ($d in $imp) { $null = CE corrigir $pp --de $d.de --ate $d.ate --confirmar }
    if ($imp.Count -gt 0) {
        $co = Get-Content (Join-Path $pp "trabalho\correcoes.json") -Raw -Encoding utf8 | ConvertFrom-Json
        Conferir (@($co.correcoes).Count -ge 1) "corrigir --confirmar registrou $($imp.Count) duvidosa(s) com o texto original"
    }
    $ed = @{ titulo = "Teste do CI: edição"; pergunta = "o editor funciona?"; trechos = @(@{ de = 0; ate = [int]($n - 1); papel = "conclusão" }) } | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText((Join-Path $pp "trabalho\edicao.json"), $ed, (New-Object Text.UTF8Encoding $false))
    Conferir ((CE plano $pp) -eq 0) "plano válido ($n palavras)"
    Conferir ((CE exportar $pp) -ne 0) "exportar sem prévia é recusado"
    Conferir ((CE previa $pp) -eq 0) "prévia gerada"
    $previa = Join-Path $pp "saida\previa_9x16.mp4"
    Conferir ((Test-Path $previa) -and ((Tamanho $previa) -eq "540,960")) "prévia 540x960"
    Conferir (Test-Path (Join-Path $pp "saida\previa_quadros.jpg")) "folha de quadros da prévia"
    Conferir ((CE exportar $pp) -eq 0) "vídeo final exportado depois da prévia"
    $final = Get-ChildItem (Join-Path $pp "saida") -Filter "*_9x16.mp4" | Where-Object Name -ne "previa_9x16.mp4" | Select-Object -First 1
    Conferir (($null -ne $final) -and ((Tamanho $final.FullName) -eq "1080,1920")) "final 1080x1920: $($final.Name)"
    Conferir (-not (Get-ChildItem (Join-Path $pp "saida") -Filter "*.parcial.mp4")) "nenhum arquivo pela metade"
}
Conferir ((Get-FileHash $longo).Hash -eq $hashLongo) "vídeo original da edição intacto"

Etapa "Nada novo fora da pasta escolhida"
Novos "nenhum arquivo ou pasta novo em USERPROFILE, APPDATA, LOCALAPPDATA e TEMP"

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
$sobra = Join-Path $Pasta "dados"
if (Test-Path $sobra) {
    Get-ChildItem -Recurse -Force $sobra | Select-Object -First 40 | ForEach-Object { Write-Host "  sobrou: $($_.FullName)" }
    Get-Process node, claude -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  processo: $($_.Name) $($_.Id) $($_.Path)" }
}
Conferir (-not (Test-Path $sobra)) "pasta dados removida"
Conferir (-not (Test-Path (Join-Path $Pasta "config.json"))) "config.json removido"
Conferir (-not (Test-Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeEdita")) "registro do Windows limpo"
Conferir (-not (Test-Path $menu)) "atalhos removidos"
$cred = & cmdkey /list | Select-String "ClaudeEdita"
Conferir ($null -ne $cred) "chave da Groq preservada no Gerenciador de Credenciais"
& cmdkey /delete:"GROQ_API_KEY@ClaudeEdita" | Out-Null
Novos "depois de tudo (atualizar, voltar, desinstalar): nada novo fora da pasta"
$env:TEMP = $env:TMP = Join-Path $env:RUNNER_TEMP "temp-do-teste"
if ($claude) {
    $lista = & claude plugin list 2>&1 | Out-String
    Conferir ($lista -notmatch "claudeedita@claudeedita-local") "plugin removido do Claude Code"
    Conferir (-not (Test-Path (Join-Path $env:CLAUDE_CONFIG_DIR "plugins\cache\claudeedita-local"))) "cópia do plugin no Claude Code apagada"
}

Write-Host ""
if ($falhas) { Write-Host "$falhas FALHA(S)"; exit 1 }
Write-Host "TUDO OK"
exit 0
