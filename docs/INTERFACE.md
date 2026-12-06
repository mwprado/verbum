# Interface Verbum — leitura e consulta

A interface GTK4/libadwaita tem três áreas: dicionários à esquerda,
lista de verbetes ao centro e leitura à direita. O cabeçalho lateral
exibe o título Verbum (Adw.WindowTitle) e o menu, sem ícone de aplicativo.
O ícone oficial permanece no lançador e na janela Sobre. O campo de
pesquisa permanece visível diretamente no cabeçalho principal, como
no Nautilus. O seletor de escopo ocupa uma segunda linha somente
durante a pesquisa. A fonte atual aparece no título da lista.

## Modo livro

Com a consulta vazia, abre-se o dicionário selecionado em ordem de índice.
A barra # A–Z fica sob a lista, com a letra ativa destacada. Os botões
Anterior e Próximo percorrem os verbetes, incluindo homógrafos. Uma janela
limitada de entradas é consultada por chave sem carregar todo o léxico.
A posição de leitura é guardada por dicionário durante a sessão.

## Modo busca

Ao digitar, a lista muda para resultados por relevância e exibe o seletor
dicionário atual / Todos os dicionários. Os filtros de idioma e tipo
continuam válidos. O índice alfabético é ocultado, mas Anterior/Próximo
permanecem e percorrem os resultados. Limpar a consulta restaura a
posição de leitura. Ctrl+F focaliza o campo. Cada resultado global
identifica a sua fonte. O conteúdo lexical não é fundido.

A interface não altera o esquema VLF, nem a semântica da busca,
e não introduz trigramas.
