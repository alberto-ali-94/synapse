enum NovaVisualState: String {
    case idle = "Riposo"
    case listening = "Ascolto"
    case thinking = "Pensiero"
    case speaking = "Risposta"
}

struct NovaRenderSettings {
    var state = NovaVisualState.idle
    var conversationActive = false
    var audioLevel = 0.0
    var paused = false
    var reduced = false
}
