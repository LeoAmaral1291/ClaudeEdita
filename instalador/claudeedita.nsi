; Instalador do ClaudeEdita para Windows (NSIS 3, licença zlib).
; Gerado pelo GitHub Actions (.github/workflows/windows.yml):
;   makensis /DVERSAO=0.1.0 /DCONSTRUCAO=<pasta com uv.exe, pacote\, *.cmd> claudeedita.nsi
;
; O que este .exe faz: copia o uv (conferido por SHA-256) e o código da versão
; para a pasta escolhida, prepara o Python 3.12 dentro dela e abre a janela
; INSTALAR EDITOR, que faz o resto (bibliotecas, FFmpeg, modelos, testes).
; Não pede administrador: tudo fica na pasta escolhida e em HKCU.

Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma

!ifndef VERSAO
  !error "defina /DVERSAO=x.y.z"
!endif
!ifndef CONSTRUCAO
  !define CONSTRUCAO "construcao"
!endif

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define NOME "ClaudeEdita"
!define CHAVE_DESINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeEdita"
!define DESINSTALADOR "Desinstalar ClaudeEdita.exe"
!define ESPACO_MB 20480 ; 20 GB

Name "${NOME}"
OutFile "INSTALAR EDITOR.exe"
InstallDir "D:\ClaudeEdita"
BrandingText "${NOME} ${VERSAO}"
VIProductVersion "${VERSAO}.0"
VIAddVersionKey /LANG=1046 "ProductName" "${NOME}"
VIAddVersionKey /LANG=1046 "FileDescription" "Instalador do ${NOME}"
VIAddVersionKey /LANG=1046 "FileVersion" "${VERSAO}"
VIAddVersionKey /LANG=1046 "ProductVersion" "${VERSAO}"
VIAddVersionKey /LANG=1046 "LegalCopyright" "Projeto de código aberto"

Var VARIANTE

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalar o ${NOME} ${VERSAO}"
!define MUI_WELCOMEPAGE_TEXT "Editor de vídeos verticais com IA para o Claude Code.$\r$\n$\r$\nTudo (programa, modelos, projetos e registros) fica na pasta que você escolher a seguir. São necessários 20 GB livres nesse disco.$\r$\n$\r$\nSeus vídeos originais nunca são alterados. Nada é pago."
!insertmacro MUI_PAGE_WELCOME
!define MUI_DIRECTORYPAGE_TEXT_TOP "Escolha onde instalar. Sugestão: um disco com bastante espaço (o padrão é D:\ClaudeEdita)."
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE VerificarPasta
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Falta pouco"
!define MUI_FINISHPAGE_TEXT "O Python foi preparado. Agora a janela INSTALAR EDITOR vai baixar as bibliotecas, o FFmpeg e os modelos e testar tudo (inclusive a placa de vídeo)."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION AbrirJanela
!define MUI_FINISHPAGE_RUN_TEXT "Abrir a janela INSTALAR EDITOR agora"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "PortugueseBR"

Function AbrirJanela
  Exec '"$INSTDIR\programa\versoes\${VERSAO}\.venv\Scripts\pythonw.exe" -m claudeedita.instalacao.janela --pasta "$INSTDIR"'
FunctionEnd

Function .onInit
  ReadRegStr $0 HKCU "${CHAVE_DESINST}" "InstallLocation"
  ${If} $0 != ""
    StrCpy $INSTDIR $0 ; já instalado: reinstala/atualiza no mesmo lugar
  ${ElseIfNot} ${FileExists} "D:\*.*"
    StrCpy $INSTDIR "$PROFILE\ClaudeEdita"
  ${EndIf}
  ${GetParameters} $1
  ClearErrors
  ${GetOptions} $1 "/VARIANTE=" $VARIANTE ; só para testes (cpu|cu126)
FunctionEnd

; Pasta válida e com 20 GB livres ANTES de copiar qualquer coisa.
Function VerificarPasta
  StrLen $0 $INSTDIR
  ${If} $0 <= 3
    MessageBox MB_ICONSTOP "Escolha uma pasta, não a raiz do disco (ex.: D:\ClaudeEdita)." /SD IDOK
    Abort
  ${EndIf}
  StrCpy $1 $INSTDIR 2 0
  StrCpy $2 $INSTDIR 1 1
  ${If} $2 != ":"
    MessageBox MB_ICONSTOP "Escolha uma pasta num disco deste computador (ex.: D:\ClaudeEdita)." /SD IDOK
    Abort
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\config.json"
    Return ; reinstalação: a janela confere o espaço descontando os modelos já baixados
  ${EndIf}
  ClearErrors
  ${DriveSpace} "$1\" "/D=F /S=M" $3
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "Não foi possível ler o espaço livre do disco $1." /SD IDOK
    Abort
  ${EndIf}
  ${If} $3 < ${ESPACO_MB}
    IntOp $4 $3 / 1024
    MessageBox MB_ICONSTOP "O disco $1 tem $4 GB livres; são necessários 20 GB.$\r$\nLibere espaço ou escolha outro disco." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "${NOME}" SecPrincipal
  SectionIn RO
  Call VerificarPasta ; também na instalação silenciosa (/S)
  SetOutPath "$INSTDIR\programa"
  File "${CONSTRUCAO}\uv.exe"
  File "${CONSTRUCAO}\preparar.cmd"
  ; a versão só vale depois do teste final da janela (marca .completa)
  Delete "$INSTDIR\programa\versoes\${VERSAO}\.completa"
  SetOutPath "$INSTDIR\programa\versoes\${VERSAO}"
  File /r "${CONSTRUCAO}\pacote\*.*"
  SetOutPath "$INSTDIR"
  File "${CONSTRUCAO}\claudeedita.cmd"
  CreateDirectory "$INSTDIR\Projetos"
  CreateDirectory "$INSTDIR\registros"
  WriteUninstaller "$INSTDIR\${DESINSTALADOR}"

  WriteRegStr HKCU "${CHAVE_DESINST}" "DisplayName" "${NOME}"
  WriteRegStr HKCU "${CHAVE_DESINST}" "DisplayVersion" "${VERSAO}"
  WriteRegStr HKCU "${CHAVE_DESINST}" "Publisher" "${NOME} (código aberto)"
  WriteRegStr HKCU "${CHAVE_DESINST}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${CHAVE_DESINST}" "UninstallString" '"$INSTDIR\${DESINSTALADOR}"'
  WriteRegStr HKCU "${CHAVE_DESINST}" "QuietUninstallString" '"$INSTDIR\${DESINSTALADOR}" /S'
  WriteRegDWORD HKCU "${CHAVE_DESINST}" "NoModify" 1
  WriteRegDWORD HKCU "${CHAVE_DESINST}" "NoRepair" 1
  WriteRegDWORD HKCU "${CHAVE_DESINST}" "EstimatedSize" 12500000 ; KB

  CreateDirectory "$SMPROGRAMS\${NOME}"
  CreateShortCut "$SMPROGRAMS\${NOME}\${NOME} - Instalador.lnk" "$INSTDIR\programa\versoes\${VERSAO}\.venv\Scripts\pythonw.exe" '-m claudeedita.instalacao.janela --pasta "$INSTDIR"'
  CreateShortCut "$SMPROGRAMS\${NOME}\${NOME} - Diagnóstico.lnk" "$SYSDIR\cmd.exe" '/c ""$INSTDIR\claudeedita.cmd" diagnostico & pause"'
  CreateShortCut "$SMPROGRAMS\${NOME}\${NOME} - Atualizar.lnk" "$SYSDIR\cmd.exe" '/c ""$INSTDIR\claudeedita.cmd" atualizar & pause"'
  CreateShortCut "$SMPROGRAMS\${NOME}\${NOME} - Voltar versão anterior.lnk" "$SYSDIR\cmd.exe" '/c ""$INSTDIR\claudeedita.cmd" voltar-versao & pause"'
  CreateShortCut "$SMPROGRAMS\${NOME}\${NOME} - Projetos.lnk" "$INSTDIR\Projetos"
  CreateShortCut "$SMPROGRAMS\${NOME}\Desinstalar ${NOME}.lnk" "$INSTDIR\${DESINSTALADOR}"

  DetailPrint "Preparando o Python 3.12 dentro de $INSTDIR\programa (alguns minutos)..."
  nsExec::ExecToLog '"$SYSDIR\cmd.exe" /c ""$INSTDIR\programa\preparar.cmd" ${VERSAO}"'
  Pop $0
  ${If} $0 != 0
    MessageBox MB_ICONSTOP "Não foi possível preparar o Python (código $0).$\r$\nVerifique a internet e rode o instalador de novo.$\r$\nDetalhes: $INSTDIR\registros\preparar.log" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}

  ${If} ${Silent} ; instalação silenciosa: faz tudo sem janela
    ${If} $VARIANTE != ""
      StrCpy $VARIANTE "--variante $VARIANTE"
    ${EndIf}
    DetailPrint "Instalando sem janela..."
    nsExec::ExecToLog '"$INSTDIR\programa\versoes\${VERSAO}\.venv\Scripts\python.exe" -m claudeedita.instalacao.janela --pasta "$INSTDIR" --sem-janela $VARIANTE'
    Pop $0
    ${If} $0 != 0
      SetErrorLevel 3
      Abort
    ${EndIf}
  ${EndIf}
SectionEnd

; ---------- desinstalação: nunca apaga Projetos, vídeos ou credenciais ----------

Var OPCOES

Function un.onInit
  ${IfNot} ${FileExists} "$INSTDIR\programa\versoes\*.*"
    MessageBox MB_ICONSTOP "Esta pasta não parece uma instalação do ${NOME}. Nada foi apagado." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "Uninstall"
  StrCpy $OPCOES ""
  MessageBox MB_YESNO|MB_ICONQUESTION "Apagar também os modelos de transcrição (4,4 GB)?$\r$\n$\r$\nSe responder Não, eles ficam em $INSTDIR\modelos e uma reinstalação não precisa baixá-los de novo." /SD IDNO IDNO sem_modelos
    StrCpy $OPCOES "$OPCOES --modelos"
  sem_modelos:
  MessageBox MB_YESNO|MB_ICONQUESTION "Apagar também a chave da Groq guardada no Gerenciador de Credenciais do Windows?" /SD IDNO IDNO sem_chave
    StrCpy $OPCOES "$OPCOES --chave-groq"
  sem_chave:

  ; Projetos e vídeos: o desinstalar do editor só apaga uma lista fixa de itens.
  nsExec::ExecToLog '"$SYSDIR\cmd.exe" /c ""$INSTDIR\claudeedita.cmd" desinstalar$OPCOES"'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Aviso: parte dos arquivos de dados ficou na pasta (código $0)."
  ${EndIf}

  ; temporários do próprio processo que desinstalou (só podem sair depois que ele termina)
  RMDir "$INSTDIR\dados\temp" ; só se estiver vazia
  RMDir "$INSTDIR\dados" ; só se estiver vazia
  RMDir /r "$INSTDIR\programa"
  Delete "$INSTDIR\claudeedita.cmd"
  Delete "$INSTDIR\${DESINSTALADOR}"
  RMDir "$INSTDIR\Projetos" ; só se estiver vazia
  RMDir "$INSTDIR"          ; só se estiver vazia

  Delete "$SMPROGRAMS\${NOME}\*.lnk"
  RMDir "$SMPROGRAMS\${NOME}"
  DeleteRegKey HKCU "${CHAVE_DESINST}"
  ${If} ${FileExists} "$INSTDIR\Projetos\*.*"
    MessageBox MB_ICONINFORMATION "Seus projetos continuam em $INSTDIR\Projetos." /SD IDOK
  ${EndIf}
SectionEnd
