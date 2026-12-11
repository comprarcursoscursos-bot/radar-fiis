# Radar Swing Trade de FIIs

Site com um robô que opera sozinho uma **carteira de demonstração de R$ 5.000** em FIIs da B3, seguindo as regras do projeto (rompimento com reteste, stop, alvo e limites de risco). Nenhuma ordem vai para corretora: é paper trading.

Tudo roda de graça no GitHub:

- **GitHub Actions** roda o robô a cada 15 minutos durante o pregão (atualiza as cotações) e às 18h45 (processa o dia: vendas no stop/alvo, sinais novos, compras para a abertura seguinte).
- **GitHub Pages** publica o site, que recarrega os dados sozinho a cada minuto.

## Colocar no ar (uns 10 minutos)

1. Crie uma conta em https://github.com (se não tiver).
2. Clique em **New repository**. Dê um nome (ex.: `radar-fiis`), deixe **Public** e crie.
3. Na página do repositório, clique em **uploading an existing file** e arraste **todo o conteúdo** desta pasta (inclusive a pasta `.github`; se o seu sistema esconder pastas que começam com ponto, mostre os arquivos ocultos antes). Clique em **Commit changes**.
4. Vá em **Settings → Actions → General → Workflow permissions**, marque **Read and write permissions** e salve.
5. Vá em **Settings → Pages**. Em *Source* escolha **Deploy from a branch**, branch **main**, pasta **/ (root)**, e salve.
6. Vá na aba **Actions**, abra **Radar – atualizar** e clique em **Run workflow**. Na primeira vez pode ser preciso clicar antes em *I understand my workflows, go ahead and enable them*.
7. Em 1 ou 2 minutos o site fica no endereço mostrado em **Settings → Pages** (algo como `https://seu-usuario.github.io/radar-fiis/`).

Depois disso não precisa fazer mais nada: o robô roda sozinho todo dia útil.

## Pausar, retomar, recomeçar

Aba **Actions → Robô – pausar ou retomar → Run workflow** e escolha:

| Opção | O que acontece |
|---|---|
| pausar | Para de comprar. Posições abertas continuam com stop e alvo até sair. |
| pausar e vender tudo | Para de comprar e vende as posições abertas pelo último preço. |
| retomar | Volta a operar a partir do próximo sinal. |
| recomeçar a carteira do zero | Apaga o histórico da demo e começa de novo com o capital do `config.json`. |

Também dá para editar `data/config.json` direto no GitHub (ícone de lápis) e trocar `"pausado": false` para `true`.

## Mudar capital, ativos ou regras

Edite `data/config.json`:

- `capital`: saldo inicial da demo. Depois de mudar, use "recomeçar a carteira do zero".
- `ativos`: lista de FIIs (código sem `.SA`) e segmento.
- `parametros`: as regras (médias, rompimento, reteste, stop, alvo, risco, custos). Os nomes seguem o documento do projeto; a seção "Como o robô decide" do site explica cada uma com os valores em uso.

## Limites que você precisa saber

- **Cotações**: vêm do Yahoo Finance via `yfinance`, com cerca de 15 minutos de atraso. Não é dado oficial nem em tempo real; para isso é preciso contratar um provedor licenciado da B3.
- **Agendamento**: o GitHub pode atrasar execuções agendadas em alguns minutos em horários de pico.
- **Decisões só no fechamento**: compras acontecem na abertura do pregão seguinte ao sinal; stops e alvos são conferidos pela máxima e mínima do dia, como se fossem ordens deixadas no book. Na vida real gaps e falta de liquidez podem piorar o preço.
- **Proventos** não entram no cálculo do preço nem da carteira.
- **Repositório público**: qualquer pessoa com o link vê o site e o histórico. Publicar sinais de forma habitual pode ser atividade regulada pela CVM; um aviso legal sozinho não substitui autorização. Para manter privado, o GitHub Pages exige plano pago, ou rode `python robo/radar.py` no seu computador e abra o `index.html` com um servidor local (`python -m http.server`).

## Arquivos

```
index.html                     o site
data/config.json               suas configurações (pausar, capital, ativos, regras)
data/carteira.json             memória do robô (criado na 1ª execução)
data/estado.json               dados que o site mostra (criado na 1ª execução)
robo/radar.py                  o robô
.github/workflows/radar.yml    agenda das execuções
.github/workflows/controle.yml botão de pausar / retomar
```

Testar sem internet: `python robo/radar.py --sintetico --inicio-pregoes-atras 160` gera uma carteira com preços **inventados**. Apague `data/carteira.json` e `data/estado.json` antes de subir para o GitHub.
