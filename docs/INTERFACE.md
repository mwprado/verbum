# Interface Verbum — leitura e consulta

A interface GTK4/libadwaita tem três áreas: dicionários à esquerda,
lista de verbetes ao centro e leitura à direita. O cabeçalho lateral
exibe o título Verbum (Adw.WindowTitle) e o menu, sem ícone de aplicativo.
O ícone oficial permanece no lançador e na janela Sobre. O campo de
pesquisa permanece visível diretamente no cabeçalho principal, como
no Nautilus. O seletor de escopo ocupa uma segunda linha somente
durante a pesquisa. A fonte atual aparece no título da lista.

## Barra lateral lexicográfica

Seções fixas de Gtk.ListBox, sem recolhimento e sem seletores de idioma
ou tipo. Somente categorias com obras instaladas são exibidas. Dentro
de cada seção, os nomes são ordenados alfabeticamente, sem distinção
de acento ou caixa. Cada obra aparece uma vez, conforme sua finalidade
principal declarada. Obras de aprendizagem pertencem a Significados
e acepções, independentemente de público ou língua.

Ordem: Significados e acepções; Sinônimos e antônimos; Regência;
Ortográficos; Fonéticos e ortoépicos; Etimológicos; Bilíngues e
multilíngues; Fraseológicos; Terminológicos; Ideológicos e analógicos;
Onomásticos. Funções não reconhecidas e obras interpretativas como
dicionários de sonhos permanecem acessíveis em Outros dicionários.

Os idiomas aparecem como [pt], [en], [pt-en-fr], derivados de language
e languages, com variantes regionais reduzidas ao código base e sem
duplicatas. Metadados insuficientes mantêm [und] ou [mul], sem inferir
línguas. Os códigos, slugs e manifests originais do VLF são preservados.
Para títulos legados conhecidos, a taxonomia resolve a finalidade,
o nome de apresentação e os idiomas ausentes com perfis explícitos.
Isso corrige a apresentação de fontes antigas com general/und sem
reescrever os arquivos ou o registro. Outros títulos desconhecidos
não recebem idiomas inferidos automaticamente.

## Modo livro

Com a consulta vazia, abre-se o dicionário selecionado em ordem de índice.
A barra # A–Z fica sob a lista, com a letra ativa destacada. Os botões
Anterior e Próximo percorrem os verbetes, incluindo homógrafos. Uma janela
limitada de entradas é consultada por chave sem carregar todo o léxico.
A posição de leitura é guardada por dicionário durante a sessão.

## Modo busca

Ao digitar, a lista muda para resultados por relevância e exibe o seletor
dicionário atual / Todos os dicionários. O escopo global abrange todas
as obras instaladas. O índice alfabético é ocultado, mas Anterior/Próximo
permanecem e percorrem os resultados. Limpar a consulta restaura a
posição de leitura. Ctrl+F focaliza o campo. Cada resultado global
identifica a sua fonte. O conteúdo lexical não é fundido.

A consulta não modifica os arquivos VLF. A manutenção explícita reconstrói apenas os índices derivados do conteúdo canônico.

## Pastas de dicionários compilados

Preferências → Dicionários → Pastas de dicionários permite selecionar
diretórios locais, procurar arquivos VLF recursivamente, atualizar a
lista ou desvincular a pasta. Com uma ou mais pastas cadastradas, somente
os arquivos dessas pastas integram a biblioteca ativa: lista, busca,
navegação e mídia. Não há fallback à biblioteca local antiga enquanto
uma pasta estiver cadastrada, inclusive quando estiver vazia ou
indisponível. Ao desvincular a última pasta, somente eventuais bases VLF3 locais são exibidas. Os arquivos originais não são apagados.

Entre pastas diferentes, a última pasta adicionada tem prioridade
para identidades repetidas. Dentro da mesma pasta (incluindo subpastas),
duplicatas de slug ou UUID são sinalizadas e não selecionadas
arbitrariamente. A atualização explícita reconstrói o catálogo da pasta
em transação única. Remover uma pasta ou dicionário externo só
desvincula o registro ou oculta a obra. Atualizar não restaura obras ocultas; utilize Restaurar ocultos.

A biblioteca de consulta aceita VLF 3 TEI P5. O leitor suporta o subconjunto produzido pelos conversores, não um renderizador genérico TEI. O cadastro inspeciona a estrutura,
identidade e primeiro verbete, sem certificar validade de todo o XML.
A interface e CLI usam a mesma resolução de caminhos. O comando
verbum active-paths exibe os arquivos efetivamente consultados.

A partir do release 82, as importações e reconstruções pertencem ao
pacote independente verbum-tools. O leitor não abre BGL, não contém
controles de importação e não depende de PyGlossary. Cadastre ou
atualize a pasta de VLFs compilados nas Preferências. Consulte TOOLS.md.

Desde o release 86, Atualizar pasta apenas verifica os arquivos e atualiza o cadastro em modo somente leitura. O botão Reconstruir índices refaz os índices de grafia, navegação, ordenação e texto integral (FTS5), em transação por arquivo. Exige acesso de gravação; falhas são relatadas individualmente. A consulta normal continua somente leitura. VLF 3 é o formato definitivo da biblioteca.

A manutenção de índices fica no menu de três pontos da pasta, com confirmação de escrita. Durante a operação, a barra de manutenção indica a obra e a posição no lote, tanto na janela principal quanto nas Preferências. Cancelar interrompe a operação em curso e reverte sua transação; obras já concluídas permanecem atualizadas.
