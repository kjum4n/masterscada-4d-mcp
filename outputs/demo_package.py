"""Release constants shared by the stdlib preflight and the MCP server."""
VERSION='0.117.0'
PACKAGES={'mcp':'2.3.0','fdb':'2.0.4','msgpack':'1.2.4','pydantic':None}
FIREBIRD_SHA256='29f7466e7fc4fb31fefae8029639d8614e4bf0daf45219efea683d596523e946'
SPECS={
    'station':('example.json','b13b5fb831179e62e5065f37055d90bec30d880da09fda88e4760d1ffe7c2f9a',
               'Основная станция с двумя насосами и задвижкой'),
    'reserve':('reserve.json','2564df6d5b7a8c680d5e7847865e4205bd2e812d0c742ab7e9b63a16d41a8893',
               'Дополнительное окно резервного насоса')
}
