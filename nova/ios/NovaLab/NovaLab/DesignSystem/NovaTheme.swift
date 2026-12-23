import SwiftUI

enum Vespro {
    static let ink = Color(rgb: 0xfff3e8)
    static let accentInk = Color(rgb: 0x341315)
    static let accent = LinearGradient(
        stops: [.init(color: Color(rgb: 0xffe4b2), location: 0),
                .init(color: Color(rgb: 0xff976f), location: 0.6),
                .init(color: Color(rgb: 0xff665c), location: 1)],
        startPoint: .topLeading, endPoint: .bottomTrailing
    )
    static let background = EllipticalGradient(
        stops: [.init(color: Color(rgb: 0x32171d), location: 0),
                .init(color: Color(rgb: 0x181016), location: 0.4),
                .init(color: Color(rgb: 0x0e0d12), location: 0.73)],
        center: UnitPoint(x: 0.5, y: 0.4), endRadiusFraction: 0.8
    )
}

extension Color {
    init(rgb: Int) {
        self.init(red: Double(rgb >> 16)/255, green: Double((rgb >> 8)&255)/255, blue: Double(rgb&255)/255)
    }
}
