// Shared appearance for a native Button. Its caller owns content, shape, size and interaction.
export class I2HGlassButtonModifier implements AttributeModifier<ButtonAttribute> {
  private readonly tint: ResourceColor;
  private readonly edge: ResourceColor;
  private readonly cornerRadius: number;
  private readonly edgeWidth: number;

  constructor(tint: ResourceColor, edge: ResourceColor, cornerRadius: number, edgeWidth: number) {
    this.tint = tint;
    this.edge = edge;
    this.cornerRadius = cornerRadius;
    this.edgeWidth = edgeWidth;
  }

  applyNormalAttribute(instance: ButtonAttribute): void {
    instance.backgroundBlurStyle(BlurStyle.COMPONENT_THIN);
    instance.backgroundColor(this.tint);
    instance.border({ color: this.edge, width: this.edgeWidth, radius: this.cornerRadius });
    instance.clip(true);
  }
}
