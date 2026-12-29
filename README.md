# InemacaBot

Bot para Telegram com integração de Inteligência Artificial.

## Recursos

- Integração com Telegram
- Integração com OpenRouter
- Histórico de conversas
- Controle de usuários autorizados
- Configuração por arquivo `.env`
- Arquitetura preparada para expansão

## Tecnologias

- Python 3
- python-telegram-bot
- OpenRouter API
- python-dotenv

## Estrutura

```
inemacabot/
│
├── bot.py
├── ai_client.py
├── config.py
├── conversation_history.py
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## Instalação

Clone o projeto:

```bash
git clone https://github.com/olavorib782-maker/inemacabot.git
```

Instale as dependências:

```bash
pip install -r requirements.txt
```

Crie um arquivo `.env` usando como modelo o `.env.example`.

Execute:

```bash
python bot.py
```

## Configuração

Exemplo:

```env
TELEGRAM_BOT_TOKEN=SEU_TOKEN
TELEGRAM_ALLOWED_USER_ID=SEU_ID
AI_BASE_URL=https://openrouter.ai/api/v1
AI_MODEL=openrouter/free
OPENROUTER_API_KEY=SUA_CHAVE
AI_SYSTEM_PROMPT=Seu prompt
HISTORY_MAX_MESSAGES=20
```

## Licença

MIT License

### Guide tones para instrumentos transpositores

Comandos disponíveis pelo Telegram:

- `Guide tones para Dm7 | G7 | Cmaj7 | Cmaj7`
- `Guide tones para sax tenor: Dm7 | G7 | Cmaj7 | Cmaj7`
- `Guide tones para sax alto: Dm7 | G7 | Cmaj7 | Cmaj7`

A progressão de entrada deve estar em tom de concerto.

| Instrumento | Cifras | Melodia |
|---|---:|---:|
| Concerto | 0 | 0 |
| Sax tenor (Si bemol) | +2 | +14 |
| Sax alto (Mi bemol) | +9 | +9 |

Valores em semitons.

A transposição utiliza os métodos nativos do Impro-Visor.
O cliente Python complementa o MusicXML com identificação
instrumental, programa MIDI e metadados de transposição sonora.

O processamento é local, sem consumo de créditos de APIs.

Validação realizada:
- 800 testes de regressão aprovados.
- Reconhecimento dos três comandos.
- Geração real de MusicXML pelo Telegram para tenor e alto.
- Conferência das notas, cifras, armaduras e metadados.

Limitações atuais:
- Armadura original fixa em Dó maior.
- Identificação automática da tonalidade ainda não implementada.
- Reprodução sonora em leitores MusicXML ainda não validada.
- Progressões e acordes especiais sujeitos a validações futuras.

### Guide tones em duas vozes

Gera duas linhas melodicas complementares de tercas e
setimas, priorizando a conducao melodica por proximidade.

Comandos pelo Telegram:

- Guide tones duplo para Dm7 | G7 | Cmaj7 | Cmaj7
- Guide tones duplo para sax tenor: Dm7 | G7 | Cmaj7 | Cmaj7
- Guide tones duplo para sax alto: Dm7 | G7 | Cmaj7 | Cmaj7

Entrega um unico MusicXML com duas partes independentes,
canais MIDI distintos, cifras e transposicao instrumental.

Processamento local, sem consumo de creditos de IA.

Validacao: tres modalidades verificadas nos arquivos
MusicXML e 800 testes de regressao aprovados.

Limitacoes atuais: acordes com tercas e setimas suportadas,
sem controle personalizado de registro ou cruzamento de vozes.
