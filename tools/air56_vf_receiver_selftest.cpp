#include <cassert>
#include <cstdio>
#include "research_wire.h"

int main()
{
    constexpr uint32_t peer = 2026112328U;
    xp_receiver receiver{};
    uint8_t frame[43] = {0x55, 0xaa, XP_WIRE, XP_FORMAT};
    xp_put(frame + 6, peer);
    xp_put(frame + 10, 16000U);
    frame[14] = 128;
    frame[15] = frame[18] = frame[36] = 1;
    frame[38] = 64;

    auto receive = [&](uint8_t caps, uint8_t selected) {
        frame[4] = caps;
        frame[5] = selected;
        uv3_seal(frame);
        return xp_receive(&receiver, frame, peer, true, 100);
    };
    assert(receive(XP_FOC, XP_FOC));
    assert(receive(XP_VF | XP_FOC, XP_FOC));
    assert(receive(XP_VF | XP_FOC, XP_VF));
    assert(!receive(XP_FOC, XP_VF));
    assert(!receive(XP_VF | XP_FOC, 0));
    assert(!receive(XP_VF | XP_FOC, XP_ADAPTIVE_PWM));
    assert(!receive(XP_VF | XP_FOC | XP_ADAPTIVE_PWM, XP_FOC));
    assert(receive(XP_VF | XP_FOC, XP_VF));
    assert(!xp_receive(&receiver, frame, peer - 1, true, 100));
    assert(!xp_receive(&receiver, frame, peer, false, 100));
    frame[31] ^= 1;
    assert(!xp_receive(&receiver, frame, peer, true, 100));
    assert(receiver.caps == (XP_VF | XP_FOC) && receiver.selected == XP_VF);
    assert(xp_fresh(&receiver, true, 100));
    assert(!xp_fresh(&receiver, true, 2600));
    assert(!xp_fresh(&receiver, false, 100));
    std::puts("V/f receiver cases passed");
}
