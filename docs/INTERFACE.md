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

A interface não altera o esquema VLF, nem a semântica da busca,
e não introduz trigramas.

## Pastas de dicionários compilados

Preferências → Dicionários → Pastas de dicionários permite selecionar
diretórios locais, procurar arquivos VLF recursivamente, atualizar a
lista ou desvincular a pasta. O registro guarda caminhos absolutos e
não copia nem modifica os arquivos externos. Identidades conflitantes
não são substituídas automaticamente. A atualização é explícita.
Remover uma pasta ou um dicionário externo só desvincula o registro.
Pastas indisponíveis permanecem cadastradas; bases ausentes são
omitidas da busca. Atualizar a pasta pode cadastrar novamente bases
desvinculadas individualmente.

VLF 2 e VLF 3 experimental podem ser lidos em paralelo. O leitor
TEI é um adaptador do subconjunto gerado pelo conversor atual, não
um renderizador genérico do TEI P5. O cadastro inspeciona a estrutura,
identidade e primeiro verbete, sem certificar validade de todo o XML.
Não há migração automática nem substituição de bases registradas.
