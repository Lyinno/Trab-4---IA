Grupo: Jayme Paiva, Arthur Hammond, Rafael Gama

Nome do bot: Adam Jensen

## Estratégia

### 1. Mapa na memória
O servidor informa a posição do drone. Com isso ele anota as casas que já visitou, as paredes (onde recebeu `blocked`) e onde viu itens.

Para não cair em poço, ele usa uma regra lógica: a brisa avisa que existe um poço em alguma casa vizinha, mas não diz qual. Por isso uma casa só é **segura** se já foi visitada ou se fica ao lado de uma casa visitada que não tinha brisa nem flash. O drone nunca entra numa casa que pode ter poço.

### 2. Para onde ir
Cada objetivo possível ganha uma nota:

    nota = valor / (custo para chegar + 1)

| Objetivo | Valor |
|---|---|
| Tesouro | 750 |
| Item desconhecido | 300 |
| Poção | cresce conforme a energia cai (quase zero com energia cheia) |
| Casa inexplorada | 40 |

O drone vai até o objetivo de maior nota. Um tesouro perto vale mais que um longe, e a poção só passa na frente quando a energia está baixa.

### 3. Como chegar
O caminho é calculado com o Dijkstra. O estado da busca é a casa mais a direção em que o drone está virado, porque virar também custa 1 ponto.

### 4. Ordem de decisão
A cada passo, a primeira regra verdadeira decide a ação:
1. Tem item na casa: **pega**.
2. Tem inimigo na frente e a energia está acima de 30: **atira**.
3. Levou tiro, ou está com pouca energia e há um inimigo perto: **sai da linha de tiro**.
4. Está esperando um tesouro reaparecer: **fica em cima vigiando**.
5. Nenhum dos casos acima: **vai até o objetivo de maior nota**.

### 5. Tesouros que reaparecem
Na primeira vez que pega um item, o drone espera em cima dele e mede quanto tempo ele leva para voltar. Depois disso, ele pega o item, vai fazer outra coisa e volta na hora do respawn. Assim ele acaba montando um circuito entre os tesouros que conhece.

Para não ficar preso nesse circuito:
- **Calor**: lugares onde ele levou tiro ou viu inimigos perdem valor por um tempo.
- **Disputa**: um tesouro que outro bot pega antes dele passa a valer menos.
- **Curiosidade**: quanto mais tempo ele passa sem descobrir casa nova, mais vale explorar.

### Técnicas usadas
- **Busca**: custo uniforme para planejar o caminho.
- **Lógica**: inferência de casas seguras a partir da brisa e do flash.
- **Máquina de estados**: a ordem de decisão da seção 4.
