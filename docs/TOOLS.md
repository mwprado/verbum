# Verbum Tools

Desde 0.5.0-82, três RPMs do mesmo repositório:

- verbum: consulta GTK, pastas, pesquisa e mídia.
- verbum-core: formato VLF, API SQLite, registro e leitura TEI.
- verbum-tools: adaptadores de origem, compilação, auditoria e recuperação.

Instale apenas os pacotes necessários. O tools não requer GTK. Os
adaptadores mantêm o namespace Python verbum por compatibilidade com
testes e scripts existentes; somente o RPM tools os instala.

## Compilação sem ativação

    verbum-tools compile --output ~/compiled arquivo1.pklz arquivo2.bgl
    verbum-tools compile --format houaiss --output ~/compiled dicionario-houaiss.pklz
    verbum-tools compile --format longman --output ~/compiled /caminho/ldoce5
    verbum-tools compile --format jsonl --manifest obra.toml --output ~/compiled obra.jsonl

Cada fonte é compilada separadamente, com relatório JSON e código de
saída não zero se alguma falhar. Arquivos existentes não são substituídos.
Nenhum registro da biblioteca ativa é alterado. O Houaiss codificado
tem compilação direta. Os outros adaptadores atuais ainda usam VLF2
intermediário temporário, removido ao final. Os logs de recuperação
Longman são preservados em logs/ na pasta de saída. Relax NG é opcional
via --schema; sem esquema, a conformidade TEI não é certificada.

    verbum add-folder ~/compiled
    verbum refresh-folder ~/compiled
    verbum active-paths

## Operações herdadas

    verbum-tools import --format longman /caminho/ldoce5
    verbum-tools convert-tei --output ~/compiled
    verbum-tools repair-phonetic --output ~/repaired
    verbum-tools audit-houaiss /caminho/houaiss.pklz

O comando import é legado, gera VLF2 em registro local e mantém as
restrições anteriores de biblioteca externa. Use compile para produção
nova. Scripts antigos com verbum import/convert-tei/compile-houaiss
continuam delegando ao tools quando instalado. Não há importador GTK
neste release; a futura interface de revisão OCR será desenvolvida
separadamente. A leitura VLF2 é mantida por compatibilidade; áudio
legado não incorporado pode requerer o leitor Longman do tools.
