import json,sys
OPS={
 "mesh.cube":("criarCubo","Cria um cubo","criarCubo 2 [0 0 1]"),
 "mesh.cylinder":("criarCilindro","Cria um cilindro","criarCilindro 0.35 3 [0 0 1.5]"),
 "mesh.sphere":("criarEsfera","Cria uma esfera"),
 "mesh.extrude":("extrudar","Puxa as faces selecionadas","extrudar painel 0.8"),
 "mesh.selectFacing":("selecionarVoltadas","Seleciona faces viradas para uma direção"),
 "mesh.loopCut":("cortarAnel","Insere um anel de arestas pela topologia de quadriláteros"),
 "mesh.loft":("criarPorSeções","Conecta anéis de seção ordenados em uma malha",
              "criarPorSeções [[[-1 -1 0][-1 1 0][1 1 0][1 -1 0]][[-0.7 -0.7 2][-0.7 0.7 2][0.7 0.7 2][0.7 -0.7 2]]] [0 0 0]"),
 "mesh.join":("unirMalhas","Une vários objetos numa só malha"),
 "mesh.separate":("separarPartes","Separa partes desconectadas em objetos"),
 "mesh.toLevel":("converterNivel","Converte a seleção entre vértice/aresta/face/elemento/objeto"),
 "material.paint":("pintar","Cria um material e aplica a um ou vários objetos",'pintar coluna "#C0392B"'),
 "modifier.subsurf":("suavizar","Subdivide a superfície","suavizar coluna 2"),
 "object.moveTo":("moverPara","Coloca o objeto numa coordenada"),
 "render.still":("renderizar","Renderiza o quadro atual"),
}
PW={"object":"objeto","objects":"objetos","sections":"seções","caps":"tampas","name":"nome","location":"posição","size":"tamanho","radius":"raio",
    "depth":"altura","offset":"distância","color":"cor","levels":"nível","direction":"direção",
    "path":"caminho","segments":"segmentos"}
PD={"object":"nome do objeto","objects":"um ou vários objetos","location":"onde colocar [x y z]","size":"tamanho","radius":"raio",
    "depth":"altura","color":'cor: "#C0392B" ou [r g b]',"offset":"distância",
    "levels":"nível de subdivisão","direction":"para onde aponta, ex. [0 0 1]",
    "sections":"anéis ordenados de pontos [x y z]","caps":"fechar as duas pontas (padrão: sim)"}
pack={"locale":"pt-BR","name":"Português (pacote parcial, demonstração)",
 "hidden":["event.on","event.off","event.emit"],
 "runtime":{"on":"quando","off":"pararDeOuvir","emit":"emitir","listen":"ouvir","event_arg":"evento",
   "name_arg":"nome","handler_arg":"tratador","seconds_arg":"segundos","data_arg":"dados",
   "options_arg":"opções","interval_opt":"intervalo"},
 "events":{"frame":"mudançaDeQuadro","custom":"personalizado"},
 "fields":{},"errors":{"no_object":"objeto não encontrado: {name}"},
 "paramWords":PW,"paramDocs":PD,"ops":{}}
for oid,row in OPS.items():
    e={"word":row[0],"doc":row[1]}
    if len(row)>2: e["example"]=list(row[2:])
    pack["ops"][oid]=e
with open(sys.argv[1], "w", encoding="utf-8") as _fh:
    json.dump(pack, _fh, ensure_ascii=False, indent=2)
    _fh.write("\n")          # 文件以换行结尾
print("pt-BR:",len(pack["ops"]),"words")
