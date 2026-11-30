// $MinimumShaderProfile: ps_4_0
// ============================================================================
// VLC4MVC-PC / MPC-VR DirectX 11 Pixel Shader: SBS to Frame Packing 3D (1920x2205)
// ============================================================================
// Input: Side-by-Side stereo (Left half: Left Eye, Right half: Right Eye)
// Output: 1920x2205 total raster
//   - Top 1080 lines: Left Eye
//   - Middle 45 lines: Solid Black Blanking Gap
//   - Bottom 1080 lines: Right Eye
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
    float gapNorm = 45.0 / outH;
    float halfOutNorm = (1.0 - gapNorm) * 0.5;

    if (coord.y < halfOutNorm)
    {
        // Map top output half to left side of source [0.0 .. 0.5]
        float srcY = coord.y / halfOutNorm;
        float srcX = coord.x * 0.5;
        return tex.Sample(samp, float2(srcX, srcY));
    }
    else if (coord.y < halfOutNorm + gapNorm)
    {
        // 45-line blanking gap
        return float4(0.0, 0.0, 0.0, 1.0);
    }
    else
    {
        // Map bottom output half to right side of source [0.5 .. 1.0]
        float srcY = (coord.y - halfOutNorm - gapNorm) / halfOutNorm;
        float srcX = 0.5 + coord.x * 0.5;
        return tex.Sample(samp, float2(srcX, srcY));
    }
}
