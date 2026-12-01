suppressPackageStartupMessages(library(ggplot2))
args <- commandArgs(trailingOnly=TRUE); folder <- args[1]
s <- jsonlite::fromJSON(file.path(folder,"spec.json"))
# These are identifiers, even when their labels look like numbers, booleans,
# or R's NA marker. CSV type inference can otherwise break discrete colours
# or silently merge/drop groups such as "01", "1", and "NA".
d <- read.csv(file.path(folder,"observations.csv"), stringsAsFactors=FALSE,
              colClasses=c(Animal="character",Condition="character",Response="numeric"),
              na.strings=character())
position <- function(x) match(x,s$order)
d$x <- position(d$Condition)-.22
a <- s$animal_means; a$x <- position(a$Condition)-.22
m <- s$emmeans; m$x <- position(m$Condition)+.22
span <- max(s$top-s$bottom,abs(s$top)*.1,1e-3)
step <- span*.13
base <- s$top+step*.55
br <- s$brackets
br$x <- pmin(position(br$group1),position(br$group2))-.22; br$xend <- pmax(position(br$group1),position(br$group2))+.22
br$y <- base+seq_len(nrow(br))*step
upper <- max(br$y)+step
if (!is.null(s$ymax)) {
  if (s$ymax < upper) stop(paste("Y-axis maximum must also include all significance brackets; minimum",upper))
  upper <- s$ymax
}
vd <- d[!d$Condition %in% s$omitted_violins,,drop=FALSE]
p <- ggplot()+
  geom_violin(data=vd,aes(x=x,y=Response,group=Condition,color=Condition),fill="white",width=.38,trim=TRUE,linewidth=.75)+
  geom_point(data=a,aes(x=x,y=Response,color=Condition),shape=21,fill="white",size=2.6,stroke=.8,position=position_jitter(width=.035,height=0,seed=42))+
  geom_col(data=m,aes(x=x,y=estimate,color=Condition),fill="white",width=.28,linewidth=.75)+
  geom_errorbar(data=m,aes(x=x,ymin=estimate-SE,ymax=estimate+SE,color=Condition),width=.12,linewidth=.75)+
  geom_segment(data=br,aes(x=x,xend=xend,y=y,yend=y),linewidth=.6)+
  geom_segment(data=br,aes(x=x,xend=x,y=y,yend=y-step*.2),linewidth=.6)+
  geom_segment(data=br,aes(x=xend,xend=xend,y=y,yend=y-step*.2),linewidth=.6)+
  geom_text(data=br,aes(x=(x+xend)/2,y=y+step*.27,label=label),size=3)+
  scale_color_manual(values=unlist(s$colors),guide="none")+
  scale_x_continuous(breaks=seq_along(s$order),labels=unlist(s$labels[s$order]),expand=expansion(add=.55))+
  coord_cartesian(xlim=c(.35,length(s$order)+.65),ylim=c(s$bottom,upper),expand=FALSE)+
  labs(x=s$x_title,y=s$y_title,subtitle=if(length(s$order)>2)paste("Omnibus",s$omnibus)else NULL)+
  theme_classic(base_size=12)+theme(axis.line=element_line(color="black",linewidth=.65),axis.text=element_text(color="black"),plot.margin=margin(12,12,12,12))
ggsave(file.path(folder,"figure.png"),p,width=s$width,height=s$height,units="in",dpi=300,bg="white")
ggsave(file.path(folder,"figure.pdf"),p,width=s$width,height=s$height,units="in",device=cairo_pdf,bg="white")
