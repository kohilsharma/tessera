import {
  Column,
  CreateDateColumn,
  Entity,
  JoinColumn,
  ManyToOne,
  PrimaryGeneratedColumn,
  UpdateDateColumn,
} from "typeorm";
import { GenerationRun } from "./GenerationRun";
import { STORY_CATEGORIES, StoryCategory, Story } from "./Story";
import { User } from "./User";

// ADR-0012: the course's mandated "owned core business entity", and since
// chapter 04 item 5 a Brief is one Story plus the generation it froze
// (ADR-0002, rewritten in the same chapter). `articleCapacityLimit` stays a
// real rule on a real number, repurposed: it caps how many evidence rows the
// Brief's frozen generation may carry. coverImageKey is a StorageProvider key
// (see routes/briefs.ts's cover-image upload), nullable until an owner uploads
// one.
export const DEFAULT_ARTICLE_CAPACITY_LIMIT = 20;

@Entity("intelligence_briefs")
export class IntelligenceBrief {
  @PrimaryGeneratedColumn("uuid")
  id!: string;

  @Column({ type: "varchar" })
  title!: string;

  @Column({ type: "text", nullable: true })
  note!: string | null;

  @Column({ type: "varchar" })
  category!: StoryCategory;

  // The course-required capacity field, repurposed rather than dropped: with no
  // Articles to pin, what it caps is the frozen generation's evidence rows.
  // Enforced in routes/briefs.ts wherever a run is saved into a Brief.
  @Column({ type: "int", default: DEFAULT_ARTICLE_CAPACITY_LIMIT })
  articleCapacityLimit!: number;

  @Column({ type: "varchar", nullable: true })
  coverImageKey!: string | null;

  // The Story this Brief is built on — the half of the composition that always
  // existed through GenerationRun.story and is now stated directly.
  @ManyToOne(() => Story, { onDelete: "CASCADE" })
  @JoinColumn({ name: "storyId" })
  story!: Story;

  @Column({ type: "uuid" })
  storyId!: string;

  // The generation this Brief froze (#55, ADR-0027). Null for a Brief assembled
  // by hand. A saved analysis keeps its claims while its Story regenerates,
  // because the run is immutable and this points at that exact run rather than
  // at "the Story's current analysis". A Brief with a run always holds one whose
  // storyId matches its own — the route refuses anything else.
  @ManyToOne(() => GenerationRun)
  @JoinColumn({ name: "generationRunId" })
  generationRun!: GenerationRun | null;

  @Column({ type: "uuid", nullable: true })
  generationRunId!: string | null;

  @ManyToOne(() => User, { onDelete: "CASCADE" })
  @JoinColumn({ name: "ownerId" })
  owner!: User;

  @Column({ type: "uuid" })
  ownerId!: string;

  @CreateDateColumn({ type: "timestamptz" })
  createdAt!: Date;

  @UpdateDateColumn({ type: "timestamptz" })
  updatedAt!: Date;
}

export { STORY_CATEGORIES as BRIEF_CATEGORIES };
