#!/usr/bin/env python
"""GameAI.py: decisões do bot - INF1771 Desafio dos Drones.

Técnicas: mapa com inferência lógica (brisa/flash), busca de custo uniforme
(Dijkstra = A* com h=0) sobre estados (x, y, direção), escolha de objetivo
por utilidade e uma máquina de estados simples para pegar, atirar, fugir e
esperar respawn. Nada é guardado entre partidas: Reset() zera tudo.
"""

import heapq
import math
import time

LARGURA, ALTURA = 59, 34
DIRECOES = ["north", "east", "south", "west"]
DELTA = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}
OPOSTA = {"north": "south", "south": "north", "east": "west", "west": "east"}

VALOR_TESOURO = 750          # blueLight pode ser moeda (+1000) ou anel (+500)
VALOR_ITEM_FRACO = 300       # weakLight: não sabemos o que é
VALOR_EXPLORAR = 40
VALOR_POCAO_MAX = 2000       # valor da poção com energia 0; cai com o quadrado da energia
ENERGIA_MAX_POCAO = 90       # acima disso pegar poção só desperdiça

PENALIDADE_PERIGO = 30       # custo extra das casas na linha de tiro depois de levar dano
DURACAO_PERIGO = 2.0         # segundos

ENERGIA_MIN_COMBATE = 30     # com 3 tiros de vida ou menos, foge em vez de trocar tiro
DURACAO_OCUPADA = 2.0        # segundos evitando a casa onde um inimigo nos bloqueou
MAX_ERROS_TIRO = 3
PAUSA_TIRO = 2.0             # segundos sem atirar depois de errar demais

MARGEM_RESPAWN = 3           # ações de folga para chegar um pouco antes do respawn
TOLERANCIA_RESPAWN = 2.0     # segundos esperando além do respawn previsto
MAX_ESPERA_APRENDER = 120.0  # se não voltar nesse tempo, o item é dado como "não reaparece"
DIST_DESISTIR = 5
RAIO_CALOR = 5               # casas ao redor de um evento de perigo que ficam "quentes"
MEIA_VIDA_CALOR = 30.0       # segundos para o calor de um evento cair pela metade
PESO_CALOR = {"damage": 1.0, "enemy": 0.5, "steps": 0.3}
FATOR_DISPUTA = 0.7          # cada vez que outro bot pega o tesouro antes, ele vale 30% menos
CURIOSIDADE_POR_SEG = 2.0
CURIOSIDADE_MAX = 200.0
HISTERESE = 0.8              # mantém o alvo atual se ele valer pelo menos 80% do melhor
INTERVALO_VARREDURA = 1.0    # girar custa 1 ponto; uma vez por segundo basta para vigiar


class Item:
    def __init__(self, tipo):
        self.tipo = tipo            # "blue", "red" ou "weak"
        self.disponivel = True
        self.sumiu_em = None        # instante em que o vimos sumir (só quando estávamos em cima)
        self.respawn_em = None      # previsão de volta
        self.esperar_ate = None     # limite da espera em cima dele
        self.morto = False          # esperamos e não voltou
        self.disputas = 0           # vezes que outro bot pegou antes de nós


class GameAI:

    def __init__(self):
        self.pos = (0, 0)
        self.dir = "north"
        self.estado = ""
        self.pontos = 0
        self.energia = 100
        self.ultima_chamada = 0.0
        self.Reset()

    def Reset(self):
        self.visitadas = set()
        self.paredes = set()
        self.sem_poco = set()
        self.sem_tele = set()
        self.itens = {}
        self.respawn = {}           # tipo -> segundos aprendidos nesta partida
        self.perigo = {}            # casa -> instante em que deixa de ser perigosa
        self.ocupadas = {}          # casa -> até quando evitar (inimigo parado nela)
        self.eventos_perigo = []    # (casa, instante, peso) de dano, inimigo visto e passos
        self.ultimo_evento = {}     # tipo -> instante, para não registrar o mesmo perigo 10x por segundo
        self.ultima_descoberta = time.monotonic()

        self.alvo = None
        self.luz = None
        self.inimigo_frente = False
        self.ultima_acao = ""
        self.ultima_pos_obs = None
        self.tentativas_pegar = 0
        self.tiros_sem_acerto = 0
        self.pausa_tiro_ate = 0.0

        self.aguardando = None      # ação enviada cujo resultado ainda não chegou
        self.ultimo_envio = 0.0
        self.seg_por_acao = 0.1
        self.ultima_varredura = 0.0
        self.inicio = time.monotonic()
        self._log("mapa zerado para nova partida")

    # ------------------------------------------------------------------
    # Entradas vindas do Bot

    def SetStatus(self, x, y, dir, state, score, energy):
        self.pos = (x, y)
        self.dir = dir.lower()
        self.estado = state
        self.pontos = score
        self.energia = energy
        a = self.aguardando
        if a and a["movimento"] and (self.pos, self.dir) != a["antes"]:
            a["status_mudou"] = True

    def GetObservationsClean(self):
        self._observar(set())

    def GetObservations(self, o):
        obs = {s.strip().lower() for s in o}
        # O Bot repassa notificações de tiro como uma lista só com "hit" ou "damage".
        if obs and obs <= {"hit", "damage"}:
            for e in obs:
                self.Evento(e)
            return
        self._observar(obs)

    def Evento(self, tipo):
        if tipo == "hit":
            self.tiros_sem_acerto = 0
            self._log("acertei um tiro")
        elif tipo == "damage":
            self._registrar_perigo("damage", time.monotonic())
            expira = time.monotonic() + DURACAO_PERIGO
            for casa in self._linha_de_tiro(self.pos):
                self.perigo[casa] = expira
            self._log("levei tiro: linha e coluna marcadas como perigosas")

    # ------------------------------------------------------------------
    # Observações

    def _observar(self, obs):
        self._conferir_resultado(obs)
        agora = time.monotonic()
        pos = self.pos

        chegou = pos != self.ultima_pos_obs
        if chegou:
            self.tentativas_pegar = 0
            anterior = self.itens.get(self.ultima_pos_obs)
            if anterior:
                anterior.esperar_ate = None
                # Saiu no meio da medição: o tempo fora não serve para aprender o respawn.
                if not anterior.disponivel and anterior.tipo not in self.respawn:
                    anterior.sumiu_em = None
        self.ultima_pos_obs = pos

        if pos not in self.visitadas:
            self.ultima_descoberta = agora
        self.visitadas.add(pos)
        self.sem_poco.add(pos)
        self.sem_tele.add(pos)
        vizinhos = self._vizinhos(pos)
        if "breeze" not in obs:
            self.sem_poco.update(vizinhos)
        if "flash" not in obs:
            self.sem_tele.update(vizinhos)

        self.inimigo_frente = any(s.startswith("enemy#") for s in obs)
        if self.inimigo_frente:
            self._registrar_perigo("enemy", agora)
        if "steps" in obs:
            self._registrar_perigo("steps", agora)

        if "blocked" in obs and self.ultima_acao in ("andar", "andar_re"):
            sentido = self.dir if self.ultima_acao == "andar" else OPOSTA[self.dir]
            bloqueada = self._frente(pos, sentido)
            if "steps" in obs or self.inimigo_frente:
                # Quem bloqueou foi um inimigo, não uma parede: desvia dele e, se está na frente, atira.
                self.ocupadas[bloqueada] = agora + DURACAO_OCUPADA
                if self.ultima_acao == "andar":
                    self.inimigo_frente = True
            else:
                self.paredes.add(bloqueada)

        if self.inimigo_frente and self.energia <= ENERGIA_MIN_COMBATE:
            expira = agora + DURACAO_PERIGO
            for casa in self._linha_de_tiro(pos):
                self.perigo[casa] = expira

        if "damage" in obs:
            self.Evento("damage")
        if "hit" in obs:
            self.Evento("hit")

        if "bluelight" in obs:
            self.luz = "blue"
        elif "redlight" in obs:
            self.luz = "red"
        elif "weaklight" in obs:
            self.luz = "weak"
        else:
            self.luz = None
        self._atualizar_item(pos, self.luz, chegou, agora)

    def _atualizar_item(self, pos, luz, chegou, agora):
        item = self.itens.get(pos)

        if luz:
            if item is None:
                self.itens[pos] = Item(luz)
                self._log(f"item {luz} encontrado em {pos}")
                return
            if luz != "weak":
                item.tipo = luz
            if not item.disponivel:
                if item.sumiu_em is not None:
                    self._aprender_respawn(item.tipo, agora - item.sumiu_em)
                item.disponivel = True
                item.sumiu_em = item.respawn_em = item.esperar_ate = None
                item.morto = False
            return

        if item is None:
            return

        t = self.respawn.get(item.tipo)
        if item.disponivel:
            # Acabou de ser pego (por nós ou por alguém enquanto estávamos em cima).
            item.disponivel = False
            item.sumiu_em = agora
            if self.ultima_acao == "pegar_ouro":
                item.disputas = max(0, item.disputas - 1)
            item.respawn_em = agora + t if t else None
            # Sem tempo aprendido, ficamos em cima para medir.
            item.esperar_ate = None if t else agora + MAX_ESPERA_APRENDER
        elif chegou and not item.morto and (t is None or pos == self.alvo):
            # Viemos buscar e não tinha nada: esperar em cima. Só passar por cima não conta.
            if t is None:
                item.esperar_ate = agora + MAX_ESPERA_APRENDER
            elif item.respawn_em and item.respawn_em + TOLERANCIA_RESPAWN >= agora:
                item.esperar_ate = item.respawn_em + TOLERANCIA_RESPAWN
            else:
                # Perdemos a janela: alguém pegou, espera o próximo ciclo inteiro.
                item.disputas += 1
                item.respawn_em = agora + t
                item.esperar_ate = item.respawn_em + TOLERANCIA_RESPAWN

    def _aprender_respawn(self, tipo, segundos):
        atual = self.respawn.get(tipo)
        # Medições longas podem incluir um ciclo em que outro bot pegou; fica o menor.
        if atual is None or segundos < atual:
            self.respawn[tipo] = segundos
            self._log(f"respawn de {tipo} aprendido: {segundos:.1f}s")
            for item in self.itens.values():
                if item.tipo == tipo and not item.disponivel and item.sumiu_em is not None:
                    item.respawn_em = item.sumiu_em + segundos

    # ------------------------------------------------------------------
    # Decisão

    def GetDecision(self):
        agora = time.monotonic()

        # O GetDecision só roda durante "Game"; um intervalo longo significa partida nova.
        if agora - self.ultima_chamada > 5.0:
            self.Reset()
        self.ultima_chamada = agora

        # Decidir com posição velha pode mandar dois "andar" seguidos para dentro de um poço.
        if self.aguardando and agora - self.aguardando["desde"] < 1.0:
            return ""
        self.aguardando = None

        if self.energia <= 0:
            return ""   # morto: não há o que fazer até a próxima partida

        self.perigo = {c: t for c, t in self.perigo.items() if t > agora}
        self.ocupadas = {c: t for c, t in self.ocupadas.items() if t > agora}
        acao, motivo = self._decidir(agora)
        if acao:
            self._registrar_envio(acao, agora)
            self._log(f"{acao:<14} {motivo}")
        return acao

    def _decidir(self, agora):
        item = self.itens.get(self.pos)

        tipo = item.tipo if item else self.luz
        if self.luz and self.tentativas_pegar < 3 and not (tipo == "red" and self.energia > ENERGIA_MAX_POCAO):
            return "pegar_ouro", f"luz {self.luz} na casa"

        if self.inimigo_frente and agora >= self.pausa_tiro_ate and self.energia > ENERGIA_MIN_COMBATE:
            return "atacar", "inimigo à frente"

        custos = self._calcular_custos()

        if self.pos in self.perigo:
            seguras = [c for c in custos if c not in self.perigo and c != self.pos]
            if seguras:
                alvo = min(seguras, key=lambda c: custos[c][0])
                return custos[alvo][1], f"saindo da linha de tiro para {alvo}"

        if item and not item.disponivel and item.esperar_ate is not None:
            if agora > item.esperar_ate:
                self._desistir_espera(item, agora)
            elif item.tipo == "red" or self._valor_pocao() < self._valor_item(item):
                return self._vigiar("esperando respawn em cima do item", agora)

        alvo, motivo = self._escolher_objetivo(custos, agora)
        self.alvo = alvo
        if alvo:
            return custos[alvo][1], motivo

        return self._vigiar("sem objetivo seguro", agora)

    def _vigiar(self, motivo, agora):
        if agora - self.ultima_varredura >= INTERVALO_VARREDURA:
            self.ultima_varredura = agora
            return "virar_direita", f"{motivo}, vigiando"
        return "", ""

    def _desistir_espera(self, item, agora):
        t = self.respawn.get(item.tipo)
        if t is None:
            item.morto = True
            self._log(f"item {item.tipo} não reapareceu em {MAX_ESPERA_APRENDER:.0f}s, ignorando")
        else:
            item.respawn_em = agora + t
        item.esperar_ate = None

    def _escolher_objetivo(self, custos, agora):
        candidatos = {}   # casa -> (utilidade, motivo)

        for casa, item in self.itens.items():
            if casa == self.pos or item.morto or casa not in custos:
                continue
            custo = custos[casa][0]
            valor = self._valor_item(item)
            if valor <= 0:
                continue

            if item.disponivel:
                util = valor / (custo + 1)
            elif item.respawn_em is None:
                util = valor / (custo + 1)          # sem previsão: ir conferir (e medir, se ainda não sabe)
            else:
                faltam = (item.respawn_em - agora) / self.seg_por_acao
                if faltam <= 0:
                    if self._manhattan(casa) > DIST_DESISTIR:
                        t = self.respawn[item.tipo]
                        while item.respawn_em <= agora:
                            item.respawn_em += t
                        continue
                    util = valor / (custo + 1)
                elif faltam <= custo + MARGEM_RESPAWN or casa == self.alvo:
                    util = valor / (max(custo, faltam) + 1)
                else:
                    continue

            calor = self._calor(casa, agora)
            util /= 1 + calor
            candidatos[casa] = (util, f"indo ao item {item.tipo} em {casa}" + (f" (calor {calor:.1f})" if calor >= 0.5 else ""))

        # Muito tempo só rodando o circuito de tesouros: explorar vale cada vez mais.
        curiosidade = min(CURIOSIDADE_MAX, CURIOSIDADE_POR_SEG * (agora - self.ultima_descoberta))
        valor_explorar = VALOR_EXPLORAR + curiosidade
        if not any(i.tipo == "red" and i.disponivel for i in self.itens.values()):
            valor_explorar += 0.1 * self._valor_pocao()   # energia baixa: procurar poção

        for casa, (custo, _) in custos.items():
            if casa in self.visitadas or not self._segura(casa):
                continue
            candidatos[casa] = (valor_explorar / (custo + 1), f"explorando {casa}")

        if candidatos:
            melhor = max(candidatos, key=lambda c: candidatos[c][0])
            # Sem isso, dois alvos de valor parecido fazem o bot ir e voltar.
            if self.alvo in candidatos and candidatos[self.alvo][0] >= HISTERESE * candidatos[melhor][0]:
                melhor = self.alvo
            return melhor, candidatos[melhor][1]

        # Nada seguro para explorar: ir esperar o item que volta primeiro.
        pendentes = [(i.respawn_em, c) for c, i in self.itens.items()
                     if c in custos and c != self.pos and not i.disponivel and i.respawn_em and not i.morto]
        if pendentes:
            casa = min(pendentes)[1]
            return casa, f"aguardando respawn mais próximo em {casa}"

        # Último recurso: casa sem risco de poço, só de teletransporte.
        arriscadas = [c for c in custos if c not in self.visitadas and not self._segura(c)]
        if arriscadas:
            casa = min(arriscadas, key=lambda c: custos[c][0])
            return casa, f"sem saída segura, arriscando teletransporte em {casa}"

        return None, ""

    def _valor_item(self, item):
        if item.tipo == "red":
            return self._valor_pocao()
        base = VALOR_TESOURO if item.tipo == "blue" else VALOR_ITEM_FRACO
        return base * FATOR_DISPUTA ** item.disputas

    def _registrar_perigo(self, tipo, agora):
        if agora - self.ultimo_evento.get(tipo, 0) < 1.0:
            return
        self.ultimo_evento[tipo] = agora
        self.eventos_perigo.append((self.pos, agora, PESO_CALOR[tipo]))
        # Eventos com mais de 4 meias-vidas já não pesam quase nada.
        limite = agora - 4 * MEIA_VIDA_CALOR
        self.eventos_perigo = [e for e in self.eventos_perigo if e[1] > limite]

    def _calor(self, casa, agora):
        total = 0.0
        for (x, y), t, peso in self.eventos_perigo:
            if abs(x - casa[0]) + abs(y - casa[1]) <= RAIO_CALOR:
                total += peso * math.pow(0.5, (agora - t) / MEIA_VIDA_CALOR)
        return total

    def _valor_pocao(self):
        falta = max(0, 100 - self.energia) / 100
        return VALOR_POCAO_MAX * falta ** 2

    def _registrar_envio(self, acao, agora):
        dt = agora - self.ultimo_envio
        if dt < 1.0:
            self.seg_por_acao = 0.8 * self.seg_por_acao + 0.2 * dt
        self.ultimo_envio = agora
        self.ultima_acao = acao
        self.aguardando = {
            "movimento": acao in ("andar", "andar_re", "virar_esquerda", "virar_direita"),
            "antes": (self.pos, self.dir),
            "status_mudou": False,
            "obs": 0,
            "desde": agora,
        }

        if acao == "pegar_ouro":
            self.tentativas_pegar += 1
        elif acao == "atacar":
            self.tiros_sem_acerto += 1
            if self.tiros_sem_acerto >= MAX_ERROS_TIRO:
                self.pausa_tiro_ate = agora + PAUSA_TIRO
                self.tiros_sem_acerto = 0

    def _conferir_resultado(self, obs):
        a = self.aguardando
        if not a:
            return
        if a["movimento"]:
            # Status e observação chegam em par e em ordem: a primeira observação
            # depois do status mudado já é da casa nova.
            if a["status_mudou"] or "blocked" in obs:
                self.aguardando = None
        else:
            # Pegar/atirar não mudam a posição; duas observações garantem uma posterior à ação.
            a["obs"] += 1
            if a["obs"] >= 2:
                self.aguardando = None

    # ------------------------------------------------------------------
    # Busca: Dijkstra sobre (casa, direção), devolvendo custo e primeira ação para cada casa

    def _calcular_custos(self):
        inicio = (self.pos, self.dir)
        dist = {inicio: 0}
        primeira = {inicio: None}
        fila = [(0, 0, inicio)]
        contador = 1
        resultado = {}

        while fila:
            custo, _, estado = heapq.heappop(fila)
            if custo > dist[estado]:
                continue
            casa, d = estado
            resultado.setdefault(casa, (custo, primeira[estado]))
            # Casa com risco de teletransporte só serve como destino final.
            if casa != self.pos and not self._atravessavel(casa):
                continue

            for acao, prox_casa, prox_dir, passo in self._transicoes(casa, d):
                prox = (prox_casa, prox_dir)
                novo = custo + passo
                if novo < dist.get(prox, float("inf")):
                    dist[prox] = novo
                    primeira[prox] = primeira[estado] or acao
                    heapq.heappush(fila, (novo, contador, prox))
                    contador += 1

        return resultado

    def _transicoes(self, casa, d):
        i = DIRECOES.index(d)
        yield "virar_esquerda", casa, DIRECOES[(i - 1) % 4], 1
        yield "virar_direita", casa, DIRECOES[(i + 1) % 4], 1
        for acao, sentido in (("andar", d), ("andar_re", OPOSTA[d])):
            prox = self._frente(casa, sentido)
            if self._pode_entrar(prox):
                yield acao, prox, d, 1 + (PENALIDADE_PERIGO if prox in self.perigo else 0)

    # ------------------------------------------------------------------
    # Mapa

    def _segura(self, casa):
        return casa in self.sem_poco and casa in self.sem_tele

    def _atravessavel(self, casa):
        return casa in self.visitadas or self._segura(casa)

    def _pode_entrar(self, casa):
        # Fora da linha de tiro, não volta para ela enquanto o perigo durar.
        if casa in self.perigo and self.pos not in self.perigo:
            return False
        if casa in self.ocupadas:
            return False
        return (self._no_mapa(casa) and casa not in self.paredes
                and (casa in self.visitadas or casa in self.sem_poco))

    def _no_mapa(self, casa):
        return 0 <= casa[0] < LARGURA and 0 <= casa[1] < ALTURA

    def _frente(self, casa, d):
        dx, dy = DELTA[d]
        return (casa[0] + dx, casa[1] + dy)

    def _vizinhos(self, casa):
        return [v for v in (self._frente(casa, d) for d in DIRECOES) if self._no_mapa(v)]

    def _linha_de_tiro(self, origem):
        casas = [origem]
        for d in DIRECOES:
            c = self._frente(origem, d)
            while self._no_mapa(c) and c not in self.paredes:
                casas.append(c)
                c = self._frente(c, d)
        return casas

    def _manhattan(self, casa):
        return abs(casa[0] - self.pos[0]) + abs(casa[1] - self.pos[1])

    def _log(self, texto):
        t = time.monotonic() - getattr(self, "inicio", time.monotonic())
        print(f"[{t:6.1f}s] {self.pos} {self.dir:<5} E={self.energia:<3} P={self.pontos:<6} | {texto}")
