import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import QtCore
import '.'
import 'components'
import 'views'
import 'Backend.js' as Backend
ApplicationWindow {
    id: shell
    property var api: backend
    property var chats: []
    property var personas: []
    property var memories: []
    property var messages: []
    property string chatId: ''
    property string personaId: ''
    property string expressionRef: ''
    property string errorText: ''
    property bool connected: false
    property bool busy: false
    property int page: 0
    property var persona: personas.find(p => p.id === personaId) || null
    width: Math.min(480, Screen.desktopAvailableWidth)
    height: Screen.desktopAvailableHeight * 0.9
    visible: true; title: 'Assistant'; color: Theme.background
    palette.window: Theme.background; palette.base: Theme.surface; palette.text: Theme.text; palette.windowText: Theme.text; palette.button: Theme.raised; palette.buttonText: Theme.text; palette.highlight: Theme.accent; palette.highlightedText: Theme.onAccent
    Settings { id: prefs; category: 'appearance'; property string activeTheme: 'Mocha' }
    Connections { target: Theme; function onActiveChanged() { prefs.activeTheme = Theme.active } }
    function personaName(id) { let p = personas.find(x => x.id === id); return p ? p.name : id }
    function openChat(chat) { if (busy) return; chatId = chat.id; personaId = chat.persona_id; expressionRef = ''; messages = []; page = 0; api.loadHistory(chatId, 50) }
    function send(text) { if (busy || !chatId) return; busy = true; messages = messages.concat([{role:'user',content:text}]); api.sendMessage(chatId, personaId, text) }
    function refresh() { api.health(); api.listPersonas(); api.listChats() }
    Component.onCompleted: { Theme.active = prefs.activeTheme; refresh() }
    onPageChanged: { if (page === 1) api.listChats(); if (page === 2) api.listPersonas(); if (page === 3) api.listMemories('') }
    Connections {
        target: shell.api
        function onHealthReady(payload) { Backend.parse(payload); shell.connected = true }
        function onChatsLoaded(payload) { shell.chats = Backend.parse(payload) }
        function onPersonasLoaded(payload) { shell.personas = Backend.parse(payload) }
        function onChatCreated(payload) { shell.api.listChats(); shell.openChat(Backend.parse(payload)) }
        function onChatDeleted(id) { if (shell.chatId === id) { shell.chatId = ''; shell.messages = []; shell.personaId = ''; shell.expressionRef = '' } shell.api.listChats() }
        function onHistoryLoaded(id, payload) { if (id === shell.chatId && !shell.busy) shell.messages = Backend.toBubbles(payload) }
        function onMessageReady(payload) { let r = Backend.parse(payload); shell.busy = false; let inner = (r.message && r.message.message) ? r.message.message : (r.message || {}); let m = { role: inner.role || 'assistant', content: inner.content || '' }; shell.messages = shell.messages.concat([Object.assign({}, m, { tool_events: r.tool_events || [], warnings: r.warnings || [] })]); if (r.expression && r.expression.image_ref) shell.expressionRef = r.expression.image_ref }
        function onPersonaSaved(payload) { shell.api.listPersonas() }
        function onPersonaDeleted(id) { shell.api.listPersonas() }
        function onMemoriesLoaded(payload) { shell.memories = Backend.parse(payload) }
        function onMemoryDeleted(id) { shell.memories = shell.memories.filter(m => m.id !== id) }
        function onErrorOccurred(payload) { let e = Backend.parse(payload); shell.errorText = e.code + ': ' + e.message; if (shell.busy) { shell.busy = false; shell.api.loadHistory(shell.chatId,50) } }
    }
    Shortcut { sequence: 'Ctrl+N'; onActivated: shell.page = 1 }
    Shortcut { sequence: 'Ctrl+1'; onActivated: shell.page = 0 }
    Shortcut { sequence: 'Ctrl+R'; onActivated: shell.refresh() }
    ColumnLayout {
        anchors.fill: parent; anchors.margins: Theme.gap; spacing: Theme.gap
        RowLayout {
            Label { text: '✦  ASSISTANT'; color: Theme.accent; font.bold: true; Layout.fillWidth: true }
            IconButton { glyph: 'refresh-cw'; onClicked: shell.refresh() }
            IconButton { glyph: 'x'; onClicked: shell.close() }
        }
        CharacterCard { Layout.fillWidth: true; persona: shell.persona; expressionRef: shell.expressionRef; connected: shell.connected; visible: shell.page === 0 }
        RowLayout {
            Layout.fillWidth: true; spacing: Theme.unit
            Repeater { model: [{name:'Chat',icon:'message-circle'},{name:'History',icon:'history'},{name:'Personas',icon:'users'},{name:'Memory',icon:'brain'},{name:'Settings',icon:'settings'}]; delegate: IconButton { required property var modelData; required property int index; Layout.fillWidth: true; Layout.minimumWidth: 0; glyph: modelData.icon; text: shell.width > Theme.unit * 90 ? modelData.name : ""; display: AbstractButton.TextUnderIcon; selected: shell.page === index; onClicked: shell.page = index } }
        }
        RowLayout { visible: shell.errorText !== ''; Label { Layout.fillWidth: true; text: shell.errorText; color: Theme.error; wrapMode: Text.Wrap } IconButton { glyph:'x'; onClicked: shell.errorText = '' } }
        StackLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: shell.page
            ChatView { host: shell }
            ChatListPanel { host: shell }
            PersonaPanel { host: shell }
            MemoryPanel { host: shell }
            SettingsPanel { host: shell }
        }
        Label { text: (shell.connected ? '●' : '○') + '  LOCAL ASSISTANT'; color: Theme.muted; font.letterSpacing: Theme.unit / 3 }
    }
}
