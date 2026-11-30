// $MinimumShaderProfile: ps_4_0
// ============================================================================
// VLC4MVC-PC / MPC-VR DirectX 11 Pixel Shader: Frame Packing 3D (1920x2205)
// ============================================================================
// Standard: HDMI 1.4a 3D Specification for 1080p24 Frame Packing
// Input: Vertically stacked stereo (Top: Left Eye, Bottom: Right Eye)
// Output: 1920x2205 total raster
//   - Top 1080 lines: Left Eye (Active Video)
//   - Middle 45 lines: Solid Black Blanking Gap (Active Space Separator)
//   - Bottom 1080 lines: Right Eye (Active Video)
// Target Canvas: 1920x2205 @ 23.976Hz / 24.000Hz (Pixel Clock: 148.5 MHz)
// ============================================================================

Texture2D tex : register(t0);
SamplerState samp : register(s0);

cbuffer PS_CONSTANTS : register(b0)
{
    float px;
    float py;
    float2 wh;
};

float4 main(float4 pos : SV_POSITION, float2 coord : TEXCOORD) : SV_Target
{
    float outH = wh.y;
    // Exactly 45 vertical blanking lines according to HDMI 1.4a Frame Packing
    float gapNorm = 45.0 / outH;
    float halfOutNorm = (1.0 - gapNorm) * 0.5;

    if (coord.y < halfOutNorm)
    {
        // Top 1080 lines: Left Eye
        float srcY = (coord.y / halfOutNorm) * 0.5;
        return tex.Sample(samp, float2(coord.x, srcY));
    }
    else if (coord.y < halfOutNorm + gapNorm)
    {
        // Middle 45 lines: Active space separator (RGB 0,0,0)
        return float4(0.0, 0.0, 0.0, 1.0);
    }
    else
    {
        // Bottom 1080 lines: Right Eye
        float srcY = 0.5 + ((coord.y - halfOutNorm - gapNorm) / halfOutNorm) * 0.5;
        return tex.Sample(samp, float2(coord.x, srcY));
    }
}
