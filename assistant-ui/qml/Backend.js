.pragma library
function parse(payload) { return JSON.parse(payload) }
// A StoredMessage nests the payload under `message`; MessageBubble wants a flat
// {role, content} shape. Mock data is already flat, so both forms are accepted.
function toBubbles(payload) {
    return JSON.parse(payload).map(function (stored) {
        var inner = stored.message || stored
        return { id: stored.id || '', role: inner.role || 'assistant', content: inner.content || '' }
    })
}
function imageUrl(ref) { if (!ref) return ''; return ref.startsWith('/') ? 'file://' + ref.split('/').map(encodeURIComponent).join('/') : ref }
function avatar(persona) { return persona && persona.expressions ? persona.expressions[persona.default_expression] || '' : '' }
