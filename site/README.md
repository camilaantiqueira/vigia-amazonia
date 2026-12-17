# Site

- `index.html` é o mapa inteiro (HTML, CSS e JavaScript num arquivo só, com MapLibre e PMTiles).
- `prototipo/index.html` só redireciona para a página principal, para os links antigos continuarem funcionando.
- `servir.py` é um servidor para testar no computador: `python site/servir.py` (na raiz do repositório) e abra http://localhost:8000/site/.

De onde vêm os dados:
- no computador (`localhost`), da pasta `pipelines/saida/`;
- no site publicado, do R2;
- `?dados=r2` ou `?dados=local` no endereço forçam um dos dois.

Publicação: a Cloudflare lê o `wrangler.jsonc` na raiz do repositório e publica esta pasta a cada `git push` na `main`. Os arquivos listados em `.assetsignore` (este README e o `servir.py`) ficam fora do site.

Se o endereço do site mudar, ele precisa ser incluído no CORS do bucket `vigia-mapas` no R2, senão o mapa abre sem dados.
