import QtQuick
QtObject {
    id: mock
    signal healthReady(string payload)
    signal chatsLoaded(string payload)
    signal personasLoaded(string payload)
    signal chatCreated(string payload)
    signal chatDeleted(string chatId)
    signal historyLoaded(string chatId, string payload)
    signal messageReady(string payload)
    signal personaLoaded(string payload)
    signal personaSaved(string payload)
    signal personaDeleted(string personaId)
    signal memoriesLoaded(string payload)
    signal memorySaved(string payload)
    signal memoryDeleted(string memoryId)
    signal errorOccurred(string payload)
    property var personas: [{id:'default',name:'Astra',description:'Your local AI companion',personality:'Curious and helpful',system_prompt:'',default_expression:'neutral',expressions:{}}]
    property var chats: [{id:'demo',persona_id:'default',title:'Architecture discussion'}]
    property var histories: ({demo:[{role:'user',content:'Explain my architecture.'},{role:'assistant',content:'Your **core** stays independent of external providers.\n\n```python\nclass Provider(Protocol):\n    ...\n```',tool_events:[{name:'Memory retrieval',ok:true,message:'3 entries retrieved'}]}]})
    property var memories: [{id:'m1',persona_id:'default',text:'Prefers modular architecture.'}]
    property string pendingChat
    property Timer reply: Timer { interval: 850; onTriggered: { let result = {message:{role:'assistant',content:'This is a **mock response**. The real bridge will supply the model output.'},tool_events:[{name:'Preview',ok:true}],warnings:[]}; mock.histories[mock.pendingChat].push(result.message); mock.messageReady(JSON.stringify(result)) } }
    function health() { healthReady('{}') }
    function listChats() { chatsLoaded(JSON.stringify(chats)) }
    function listPersonas() { personasLoaded(JSON.stringify(personas)) }
    function createChat(personaId) { let c = {id:'chat-'+Date.now(),persona_id:personaId,title:'New conversation'}; chats = [c].concat(chats); histories[c.id] = []; chatCreated(JSON.stringify(c)) }
    function loadHistory(id, limit) { historyLoaded(id,JSON.stringify((histories[id] || []).slice(-limit))) }
    function deleteChat(id) { chats = chats.filter(c=>c.id!==id); delete histories[id]; chatDeleted(id) }
    function sendMessage(id, personaId, text) { histories[id].push({role:'user',content:text}); pendingChat=id; reply.restart() }
    function getPersona(id) { personaLoaded(JSON.stringify(personas.find(p=>p.id===id))) }
    function savePersona(payload) { let p=JSON.parse(payload); personas=personas.filter(x=>x.id!==p.id).concat([p]); personaSaved(payload) }
    function deletePersona(id) { if(chats.some(c=>c.persona_id===id)) { errorOccurred(JSON.stringify({code:'invalid_request',message:'Persona is in use'})); return } personas=personas.filter(p=>p.id!==id); personaDeleted(id) }
    function listMemories(id) { memoriesLoaded(JSON.stringify(memories.filter(m=>!id||m.persona_id===id))) }
    function remember(text,id) { let m={id:'m-'+Date.now(),text:text,persona_id:id}; memories=memories.concat([m]); memorySaved(JSON.stringify(m)) }
    function deleteMemory(id) { memories=memories.filter(m=>m.id!==id); memoryDeleted(id) }
}
