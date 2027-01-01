# Verbum Tools

Desde 0.5.0-89, um único SPEC gera seis RPMs:

- verbum: metapacote compatível com a instalação anterior.
- verbum-gui: interface GTK de consulta.
- verbumd: serviço lexical local, pastas, pesquisa, mídia e CLI.
- verbum-api: serviço HTTP opcional (API lexical 1.0 autenticada).
- verbum-core: formato VLF, API SQLite, registro e leitura TEI.
- verbum-tools: adaptadores de origem, compilação, auditoria e recuperação.

Veja [Services](SERVICES.md) para a instalação e comunicação dos serviços.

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
separadamente. Desde o release 85, VLF2 é apenas intermediário da compilação; o leitor aceita VLF3.

## Revisão lexicográfica e integração local com LLM (release 83)

    verbum-tools review-queue obra.vlf --output lote.jsonl --limit 100
    verbum-tools review-queue obra.vlf --output lote2.jsonl --limit 100 --after-id 100

A fila preserva XML, identificador, hash, flags e registro original quando
disponível. Consulte a página original indicada na proveniência (quando
existente). Uma LLM pode sugerir alterações em revised_xml, mas não deve
atestar aprovação sem conferência. Para aplicar, registre decision
("approved" ou "rejected"), reviewer e evidence. Uma decisão nula é ignorada.
Nenhum arquivo original é alterado. A revisão rejeita hashes desatualizados
e não permite mudar ID, idioma ou conjunto de referências de mídia.

    verbum-tools review-apply obra.vlf lote-revisado.jsonl --output revisado/obra.vlf

O histórico retém o XML anterior; source_records permanece intacto.
O índice FTS é atualizado. A aprovação é uma declaração do revisor,
não certificação automática da fidelidade à página, nem validação Relax NG.
Para Michaelis multilíngue, as vistas do mesmo registro devem ser revisadas
em conjunto; a ferramenta ainda não propaga correções entre idiomas.

    verbum-tools export-llm obra.vlf --output obra-revisada.jsonl
    verbum-tools export-llm obra.vlf --include-unreviewed --output obra-rag.jsonl

Por padrão, exporta apenas entradas explicitamente aprovadas; a opção
include-unreviewed inclui também entradas não revisadas, com seu status.
Entradas rejeitadas nunca são exportadas. Os registros incluem TEI, texto
para recuperação, idioma, identidade da obra, ID, hash, status de revisão,
validação e licença. Não há cópia de áudio, imagem ou conteúdo binário.
O uso deve respeitar a licença das fontes. O JSONL não é um dataset SFT
validado nem um corpus de treinamento autorizado automaticamente.
Não há OCR novo, chamada a modelos, interface gráfica de revisão ou
integração automática de páginas PDF neste release.

## Reindexação (release 84)

    verbum-tools reindex /caminho/*.vlf
    verbum-tools reindex /caminho/*.vlf --output ~/reindexed

O primeiro comando atualiza apenas índices auxiliares no arquivo existente, em transação SQLite. O segundo cria cópias. O XML TEI, recursos, IDs e proveniência não são modificados; VLF continua na versão 3. Novas compilações e revisões já geram os índices. A partir do release 85, bases VLF3 sem os índices devem ser atualizadas; não há busca ortográfica por streaming. A navegação por número de página continua disponível (OFFSET somente na chave). Feche o leitor para manutenção em lote. Remover uma obra externa agora a oculta persistentemente; use Restaurar ocultos ou verbum restore-hidden PASTA. Gerações anteriores de reconstruções locais são registradas em retired-generations; nenhum arquivo é apagado automaticamente.

## Atualização e manutenção (release 86)

Preferências → Dicionários → Atualizar pasta (ou `verbum refresh-folder PASTA`) verifica os VLFs e atualiza o cadastro sem escrever nos arquivos. O botão **Reconstruir índices** (ou `verbum rebuild-indexes PASTA`) recria os índices auxiliares e FTS5 a partir do TEI, em transação por arquivo, e atualiza o cadastro. Exige acesso de gravação. Falhas são relatadas individualmente. Bases VLF3 sem índices devem passar pela manutenção antes de entrar na biblioteca. VLF 3 é o formato definitivo de armazenamento e consulta; os adaptadores de produção ainda podem utilizar um formato intermediário privado.
